#!/usr/bin/env python3
"""Standalone staged and active fDisBull payload verification."""
from __future__ import annotations
import argparse
from email.parser import BytesParser
from email.policy import default
import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import zipfile

HEX = re.compile(r'[a-f0-9]{64}\Z')
SHA = re.compile(r'[a-f0-9]{40}\Z')
REPO = 'https://github.com/seeker-cyber-maker/fDisBull'
CDN = 'https://release.brewsterjennings.ca/'
NATIVE_PROFILES = {'dosbox-stable', 'dosbox-layers', 'qemu-machine', 'wine-pe64', 'wine-pe32', 'win16'}
# This verifier is copied into the prefix and must run without the CI scripts.
# The parity tests exercise its rules alongside the current CI contract.
PACKAGE_SCHEMA = 'fdisbull-package-payloads-2'
RELEASE_VERSIONS = ('0.35.0', '0.1.0.dev7')
PACKAGE_ROLES = ('core', 'shared', 'player', 'sdist', 'tool')
PACKAGE_WHEELS = ('core', 'shared', 'player')
FIRST_PARTY = {'fdisbull', 'fdisbull-core', 'fdisbull-player'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON object key')
        result[key] = value
    return result


def loads(data):
    def reject(value):
        raise ValueError('invalid JSON constant: ' + value)
    return json.loads(data, object_pairs_hook=_unique_object, parse_constant=reject)


def _normalized_distribution(metadata):
    return re.sub(r'[-_.]+', '-', str(metadata.get('Name', ''))).lower()


def _require_shared_core_pin(metadata, shared_version):
    alias = re.compile(r'(?i:fdisbull[-_.]+core)(?![A-Za-z0-9_.-])')
    pins = [str(dependency).strip() for dependency in (metadata.get_all('Requires-Dist') or [])
            if alias.match(str(dependency).strip())]
    require(len(pins) == 1 and re.fullmatch(
        r'(?i:fdisbull[-_.]+core)\s*==\s*' + re.escape(shared_version), pins[0]) is not None,
        'application must require one exact shared core pin')


def _wheel_metadata(path, expected_info=None):
    try:
        return _read_wheel_metadata(path, expected_info)
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError('invalid wheel archive') from exc


def _read_wheel_metadata(path, expected_info):
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist()
                 if name.endswith('.dist-info/METADATA') and name.count('/') == 1]
        require(len(names) == 1 and (expected_info is None or names[0] == expected_info),
                'wheel metadata missing or ambiguous')
        require(archive.getinfo(names[0]).file_size <= 2 * 1024 * 1024, 'wheel metadata too large')
        metadata = BytesParser(policy=default).parsebytes(archive.read(names[0]))
        require(len(metadata.get_all('Name', [])) == len(metadata.get_all('Version', [])) == 1,
                'wheel must have exactly one name and version')
        return metadata


def verify_wheel(path, package, version, shared_version):
    expected_info = f"{package.replace('-', '_')}-{version}.dist-info/METADATA"
    metadata = _wheel_metadata(path, expected_info)
    require(_normalized_distribution(metadata) == package and metadata.get('Version') == version,
            'wheel version or distribution differs')
    if package == 'fdisbull':
        _require_shared_core_pin(metadata, shared_version)
    elif package == 'fdisbull-core':
        require(not metadata.get_all('Requires-Dist'), 'shared wheel has runtime dependencies')
    return metadata


def read(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 16 * 1024 * 1024,
            'unsafe or oversized evidence')
    value = loads(path.read_bytes())
    require(isinstance(value, dict), 'evidence object required')
    return value


def relative(root, value):
    require(isinstance(value, str) and value and '\\' not in value, 'relative path required')
    name = PurePosixPath(value)
    require(not name.is_absolute() and str(name) == value and '..' not in name.parts
            and '.' not in name.parts, 'unsafe payload path')
    path = root / value
    require(not any(p.is_symlink() for p in (path, *path.parents) if p != root.parent),
            'payload symlink refused')
    require(path.resolve().is_relative_to(root.resolve()), 'payload escaped prefix')
    return path


def checked_ref(root, ref):
    require(isinstance(ref, dict) and isinstance(ref.get('path'), str)
            and HEX.fullmatch(str(ref.get('sha256'))) is not None, 'invalid payload reference')
    path = relative(root, ref['path'])
    require(path.is_file() and digest(path) == ref['sha256'], 'payload hash mismatch: ' + ref['path'])
    if 'size' in ref:
        require(type(ref['size']) is int and path.stat().st_size == ref['size'], 'payload size mismatch')
    return path


def _command(command, *, native=False):
    require(isinstance(command, dict) and type(command.get('returncode')) is int
            and command['returncode'] == 0, 'unsuccessful qualification command')
    argv = command.get('argv')
    require(isinstance(argv, list) and argv and all(isinstance(x, str) and x and '\x00' not in x for x in argv),
            'qualification argv missing')
    if native:
        require(type(command.get('native_cases')) is int and command['native_cases'] > 0,
                'native command has no executed cases')
        for name in ('stdout', 'stderr'):
            ref = command.get(name)
            require(isinstance(ref, dict) and isinstance(ref.get('path'), str)
                    and HEX.fullmatch(str(ref.get('sha256'))) is not None,
                    'native command output identity missing')


def validate_proofs(documents, version, source_commit, backend_hashes, resource_hashes=None):
    require(isinstance(version, str) and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version)
            and SHA.fullmatch(str(source_commit)),
            'installation version/source identity invalid')
    require(isinstance(documents, dict) and set(documents) == {'ci', 'native', 'release', 'delivery'},
            'all installation proofs required')
    ci, native, release, delivery = (documents[x] for x in ('ci', 'native', 'release', 'delivery'))
    require(ci.get('schema') == 'fdisbull-ci-qualification-1' and ci.get('status') == 'qualified'
            and ci.get('source_commit') == source_commit, 'CI qualification identity mismatch')
    require(isinstance(ci.get('package_inventory'), dict)
            and HEX.fullmatch(str(ci['package_inventory'].get('sha256'))), 'CI package inventory absent')
    require(release.get('schema') == 'fdisbull-production-release-result-1'
            and release.get('status') == 'complete' and release.get('source_sha') == source_commit
            and release.get('tag') == 'v' + version
            and release.get('release_url') == REPO + '/releases/tag/v' + version,
            'published release identity mismatch')
    require(delivery.get('schema') == 'fdisbull-cdn-delivery-1' and delivery.get('status') == 'passed'
            and delivery.get('source_sha') == source_commit
            and HEX.fullmatch(str(delivery.get('sha256')))
            and delivery.get('full_sha256') == delivery['sha256'] == delivery.get('resume_sha256')
            and type(delivery.get('size')) is int and delivery['size'] > 0,
            'complete download and resume proof required')
    pattern = re.escape(CDN + 'ci-' + version + '/') + r'transfer-[a-f0-9]{32}-fdisbull-' + re.escape(version) + '-' + source_commit + r'-chat-offline\.zip'
    require(isinstance(delivery.get('url'), str) and re.fullmatch(pattern, delivery['url'])
            and release.get('download_url') == delivery['url'], 'delivery URL identity mismatch')
    require(native.get('schema') == 'fdisbull-macos-native-qualification-1'
            and native.get('status') == 'passed' and native.get('source_commit') == source_commit
            and native.get('version') == version and native.get('platform') == 'darwin'
            and native.get('architecture') == 'arm64', 'Mac native qualification identity mismatch')
    require(isinstance(backend_hashes, dict) and backend_hashes
            and all(HEX.fullmatch(str(x)) for x in backend_hashes.values())
            and native.get('backends') == backend_hashes, 'native backend hashes mismatch')
    commands = native.get('commands')
    require(isinstance(commands, list) and commands, 'native commands missing')
    covered = set()
    for command in commands:
        _command(command, native=True)
        profiles = command.get('profiles')
        require(isinstance(profiles, list) and profiles and all(isinstance(x, str) for x in profiles)
                and len(profiles) == len(set(profiles)) and set(profiles) <= NATIVE_PROFILES
                and command['native_cases'] >= len(profiles), 'native profile evidence invalid')
        covered.update(profiles)
    require(covered == NATIVE_PROFILES, 'required Mac native profiles missing')
    if resource_hashes is not None:
        require(isinstance(resource_hashes, dict) and resource_hashes
                and native.get('resources') == resource_hashes, 'native runtime resource hashes mismatch')
    builds = native.get('build_receipts')
    require(isinstance(builds, dict) and set(builds) == set(backend_hashes), 'backend build provenance missing')
    for name, build in builds.items():
        require(isinstance(build, dict) and build.get('artifact_sha256') == backend_hashes[name]
                and HEX.fullmatch(str(build.get('upstream_sha256')))
                and (build.get('patch_sha256') is None or HEX.fullmatch(str(build['patch_sha256']))),
                'backend build/source identity mismatch')
        if 'dosbox' in name.lower():
            require(HEX.fullmatch(str(build.get('patch_sha256'))), 'DOSBox patch provenance missing')
        require(isinstance(build.get('commands'), list) and build['commands'], 'backend build commands missing')
        for command in build['commands']:
            _command(command)
    return documents


def _installed_wheel(prefix, artifact, distribution):
    wheel = checked_ref(prefix, artifact)
    installed = importlib.metadata.distribution(distribution)
    location = Path(installed.locate_file('')).resolve()
    require(location.is_relative_to(prefix / 'venv'), 'installed distribution outside candidate')
    compared = 0
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.filename.endswith('.dist-info/RECORD'):
                continue
            require('.data/' not in info.filename, 'unsupported wheel data layout')
            path = relative(location, info.filename)
            require(path.is_file() and path.read_bytes() == archive.read(info),
                    'installed wheel member mismatch: ' + info.filename)
            compared += 1
    require(compared > 0, 'empty installed wheel')
    return compared


def activation_state(prefix, base, receipt, version, source_commit, *, precheck=False):
    """Distinguish selected-but-activating from durably verified activation."""
    prefix,base=Path(prefix),Path(base)
    current=base/'current'
    selected=current.is_symlink() and current.resolve()==prefix
    status=receipt.get('status')
    require(status in ('candidate','staged_verified','activating','rolling_back','active_verified'), 'installation status invalid')
    if precheck:
        require(status=='activating' and selected, 'precheck requires selected activating candidate')
    elif status in ('activating','rolling_back'):
        raise ValueError('activation is incomplete; reconciliation required')
    elif selected:
        require(status=='active_verified', 'selected candidate is not active_verified')
    else:
        return {'status':'passed','selected_default':False,'active_default':False}
    attempt=receipt.get('activation_attempt')
    require(isinstance(attempt,str) and re.fullmatch(r'[a-f0-9]{32}',attempt), 'activation attempt invalid')
    intent_ref=receipt.get('activation_intent')
    intent_path='share/activations/'+attempt+'/intent.json'
    require(isinstance(intent_ref,dict) and set(intent_ref)=={'path','sha256'}
            and intent_ref.get('path')==intent_path, 'activation intent reference invalid')
    intent=read(checked_ref(prefix,intent_ref))
    expected_selector='releases/'+prefix.name
    require({'schema','attempt','source_commit','version','previous_selector','new_selector','staged_receipt_sha256'} <= set(intent)
            and intent.get('schema')=='fdisbull-install-activation-2'
            and intent.get('attempt')==attempt and intent.get('source_commit')==source_commit
            and intent.get('version')==version and intent.get('new_selector')==expected_selector
            and HEX.fullmatch(str(intent.get('staged_receipt_sha256')))
            and ('legacy_intent_sha256' not in intent or HEX.fullmatch(str(intent['legacy_intent_sha256'])))
            and (intent.get('previous_selector') is None or isinstance(intent['previous_selector'],str))
            and os.readlink(current)==expected_selector, 'activation intent binding mismatch')
    if precheck:
        return {'status':'prechecked','selected_default':True,'active_default':False}
    complete_ref=receipt.get('activation_complete')
    complete_path='share/activations/'+attempt+'/complete.json'
    require(isinstance(complete_ref,dict) and set(complete_ref)=={'path','sha256'}
            and complete_ref.get('path')==complete_path, 'activation completion reference invalid')
    complete=read(checked_ref(prefix,complete_ref))
    require(set(complete)=={'schema','attempt','source_commit','version','previous_selector','new_selector',
                            'intent_sha256','command_resolution','precheck_result'}
            and complete.get('schema')=='fdisbull-install-activation-complete-2'
            and complete.get('attempt')==attempt and complete.get('source_commit')==source_commit
            and complete.get('version')==version and complete.get('previous_selector')==intent['previous_selector']
            and complete.get('new_selector')==expected_selector and complete.get('intent_sha256')==intent_ref['sha256'],
            'activation completion binding mismatch')
    pre=complete.get('precheck_result')
    require(isinstance(pre,dict) and pre.get('status')=='prechecked' and pre.get('selected_default') is True
            and pre.get('active_default') is False and pre.get('version')==version
            and pre.get('source_commit')==source_commit, 'activation precheck evidence invalid')
    route=complete.get('command_resolution')
    require(isinstance(route,dict) and route.get('prefix')==str(prefix) and route.get('version')==version
            and isinstance(route.get('caller_path'),str) and bool(route['caller_path'])
            and isinstance(route.get('wrapper'),str) and bool(route['wrapper'])
            and HEX.fullmatch(str(route.get('wrapper_sha256')))
            and isinstance(route.get('native_commands'),dict) and bool(route['native_commands']),
            'activation command resolution invalid')
    native=route['native_commands']
    required={'dosbox-x','dosbox-layers','qemu-system-x86_64'}
    require(isinstance(native.get('dosbox'),str) and bool(native['dosbox'])
            and isinstance(native.get('qemu'),str) and bool(native['qemu'])
            and isinstance(native.get('targets'),list) and all(isinstance(x,str) for x in native['targets'])
            and len(native['targets'])==len(set(native['targets'])) and set(native['targets'])==required,
            'activation native command resolution invalid')
    return {'status':'passed','selected_default':True,'active_default':True}


def _package_role_name(role, name, version, shared_version):
    require(isinstance(name, str) and name and Path(name).name == name and '\\' not in name,
            'artifact name invalid')
    if role in PACKAGE_WHEELS:
        distribution = {'core': 'fdisbull', 'shared': 'fdisbull_core', 'player': 'fdisbull_player'}[role]
        expected_version = shared_version if role == 'shared' else version
        require(name == f'{distribution}-{expected_version}-py3-none-any.whl',
                'artifact name differs: ' + role)
    elif role == 'sdist':
        require(name == 'fdisbull-' + version + '.tar.gz', 'artifact name differs: ' + role)
    else:
        require(name == f'fdisbull-{version}-tool.zip', 'artifact name differs: ' + role)


def validate_package_inventory(receipt, source_commit, version):
    require(isinstance(receipt, dict), 'package inventory object required')
    require(set(receipt) == {'schema', 'source_commit', 'tracked_worktree_dirty', 'version',
                              'shared_version', 'artifacts', 'inventory_counts'},
            'package inventory fields invalid')
    require(receipt.get('schema') == PACKAGE_SCHEMA, 'package inventory schema mismatch')
    require(isinstance(source_commit, str) and SHA.fullmatch(source_commit)
            and receipt.get('source_commit') == source_commit, 'package inventory source differs')
    require(receipt.get('tracked_worktree_dirty') is False, 'package inventory is dirty')
    require(receipt.get('version') == version, 'package inventory version differs')
    shared_version = receipt.get('shared_version')
    require((version, shared_version) == RELEASE_VERSIONS, 'package version pair differs')
    artifacts = receipt.get('artifacts')
    require(isinstance(artifacts, dict) and set(artifacts) == set(PACKAGE_ROLES),
            'package inventory requires five roles')
    for role in PACKAGE_ROLES:
        row = artifacts[role]
        require(isinstance(row, dict) and set(row) == {'name', 'sha256', 'size_bytes'},
                'package artifact record invalid: ' + role)
        _package_role_name(role, row.get('name'), version, shared_version)
        require(isinstance(row['sha256'], str) and HEX.fullmatch(row['sha256']) is not None
                and type(row.get('size_bytes')) is int and row['size_bytes'] > 0,
                'package artifact identity invalid: ' + role)
    require(len({artifacts[role]['name'] for role in PACKAGE_ROLES}) == len(PACKAGE_ROLES),
            'package artifact names collide')
    require(len({row['sha256'] for row in artifacts.values()}) == len(PACKAGE_ROLES),
            'package artifact identities overlap')
    counts = receipt.get('inventory_counts')
    require(isinstance(counts, dict)
            and set(counts) == {'core', 'player', 'shared', 'source_total'}
            and all(type(value) is int and value > 0 for value in counts.values()),
            'package inventory counts invalid')
    return artifacts


def verify_prefix(prefix, manifest_path, *, activation_precheck=False):
    prefix = Path(prefix).absolute()
    require(prefix.is_dir() and not any(x.is_symlink() for x in (prefix, *prefix.parents)), 'unsafe prefix')
    manifest_path = Path(manifest_path)
    require(manifest_path == prefix / 'share/install-manifest.json', 'unexpected manifest path')
    manifest = read(manifest_path)
    require(manifest.get('schema') == 'fdisbull-system-install-manifest-1', 'install manifest schema mismatch')
    version, source_commit = manifest.get('version'), manifest.get('source_commit')
    files = manifest.get('files')
    require(isinstance(files, dict) and files, 'payload inventory missing')
    for name, ref in files.items():
        require(isinstance(ref, dict) and set(ref) == {'size', 'sha256'}, 'payload inventory invalid')
        checked_ref(prefix, {'path': name, **ref})
    payload = read(prefix / 'PAYLOAD.json')
    require(payload.get('schema') == 'fdisbull-system-payload-1' and payload.get('files') == files,
            'payload manifest differs from installation inventory')
    runtime = read(prefix / 'RUNTIME.json')
    receipt = read(prefix / 'INSTALLATION.json')
    require(runtime.get('version') == receipt.get('version') == version
            and runtime.get('source_commit') == receipt.get('source_commit') == source_commit,
            'runtime/installation identities disagree')
    base = Path(manifest.get('base', ''))
    require(base.is_absolute() and prefix.parent == base / 'releases', 'installation base mismatch')
    activation=activation_state(prefix,base,receipt,version,source_commit,precheck=activation_precheck)
    proofs = manifest.get('proofs')
    require(isinstance(proofs, dict) and set(proofs) == {'ci', 'native', 'release', 'delivery'}, 'proof references missing')
    documents = {name: read(checked_ref(prefix, ref)) for name, ref in proofs.items()}
    backends = manifest.get('backends')
    require(isinstance(backends, dict) and backends, 'backend references missing')
    for ref in backends.values():
        checked_ref(prefix, ref)
    validate_proofs(documents, version, source_commit, {k: v['sha256'] for k, v in backends.items()},
                    {name: ref['sha256'] for name, ref in files.items() if name.startswith('resources/')})
    inventory_path = prefix / 'share/proofs/ci-package-inventory.json'
    require(digest(inventory_path) == documents['ci']['package_inventory']['sha256'],
            'staged CI package inventory hash mismatch')
    inventory = read(inventory_path)
    inventory_artifacts = validate_package_inventory(inventory, source_commit, version)
    shared_version = inventory['shared_version']
    delivery_ref = documents['release'].get('delivery_receipt', {})
    require(delivery_ref.get('sha256') == proofs['delivery']['sha256'], 'release delivery receipt binding mismatch')
    for command in documents['native']['commands']:
        for stream in ('stdout', 'stderr'):
            checked_ref(prefix, command[stream])
    require(Path(sys.prefix).resolve() == (prefix / 'venv').resolve(), 'candidate venv interpreter required')
    artifacts = manifest.get('artifacts')
    require(isinstance(artifacts, dict) and set(artifacts) == set(PACKAGE_ROLES), 'five release artifacts required')
    for role, ref in artifacts.items():
        artifact = checked_ref(prefix, ref)
        row = inventory_artifacts[role]
        require(ref.get('path') == 'share/artifacts/' + row['name'], 'unexpected artifact location')
        require((row.get('name'), row.get('size_bytes'), row.get('sha256'))
                == (artifact.name, artifact.stat().st_size, ref['sha256']), 'staged CI artifact mismatch')
    compared = {}
    for package, module, role, expected_version in [
            ('fdisbull', 'fdisbull', 'core', version),
            ('fdisbull-core', 'fdisbull_core', 'shared', shared_version),
            ('fdisbull-player', 'fdisbull_player', 'player', version)]:
        require(importlib.metadata.version(package) == expected_version, 'installed package version mismatch')
        loaded = importlib.import_module(module)
        require(Path(loaded.__file__).resolve().is_relative_to(prefix / 'venv'), 'import outside candidate')
        verify_wheel(checked_ref(prefix, artifacts[role]), package, expected_version, shared_version)
        compared[role] = _installed_wheel(prefix, artifacts[role], package)
    return {**activation, 'version': version, 'source_commit': source_commit,
            'files_verified': len(files), 'payload_entries': len(files),
            'wheel_members_verified': compared, 'wheel_resources': compared}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', nargs='?', choices=['verify'], default='verify')
    parser.add_argument('--prefix', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--activation-precheck', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = verify_prefix(args.prefix, args.manifest or args.prefix / 'share/install-manifest.json',
                               activation_precheck=args.activation_precheck)
    except Exception as error:
        print(json.dumps({'status': 'failed', 'error_type': type(error).__name__, 'error': str(error)}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
