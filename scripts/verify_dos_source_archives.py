#!/usr/bin/env python3
"""Audit the two tool-only source archives with separately supplied DOSBox-X patches."""
from __future__ import annotations

import argparse
from hashlib import file_digest, sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from shutil import copyfile
from tarfile import TarError
from tempfile import TemporaryDirectory
from zipfile import BadZipFile


def _sibling(name):
    # Load the verification tools from the caller's source tree under python -I.
    spec = spec_from_file_location(name, Path(__file__).resolve().with_name(name + '.py'))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


coverage = _sibling('audit_dos_qemu_coverage')
payloads = _sibling('check_package_payloads')
dist = _sibling('check_dist')
PATCHES = ('headless-agent.patch', 'layers/headless-agent.patch')
PREFIX = 'experimental/dosbox-x/'


def references(directory):
    directory = directory.absolute()
    inventory = json.loads((coverage.ROOT / 'src/fdisbull/data/dos-migration.json').read_bytes())
    display = inventory['surface_reviews']['native-display-window']
    inputs = display['native_inputs']
    result = {}
    for name in PATCHES:
        path = directory / name
        if path.resolve() != path or not path.is_file():
            raise ValueError('Missing or redirected DOSBox-X reference ' + name)
        value = path.read_bytes()
        if sha256(value).hexdigest() != inputs[PREFIX + name]:
            raise ValueError('Changed DOSBox-X reference ' + name)
        result[PREFIX + name] = value
    return result


def _unpack(files, prefix, root):
    for name, data in files.items():
        # archive_payload has already refused links and duplicate or unsafe names.
        relative = name.removeprefix(prefix + '/')
        if (name == relative or not relative or '\\' in relative
                or Path(relative).anchor or '..' in Path(relative).parts
                or 'experimental' in Path(relative).parts):
            raise ValueError('Unexpected source archive member ' + name)
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(data)


def _candidate_archive(root, report):
    """Require current independent audits of both trees and the pinned local assessment."""
    install = _sibling('verify_qemu_dos_install')
    install.candidate_evidence(root / 'src/fdisbull')
    trusted = coverage.audit(coverage.ROOT, require_current_reviews=True)
    for audit in (trusted, report):
        identity = audit.get('candidate_review')
        if (identity != install.candidate_identity() or identity['release_authorized'] is not False
                or audit.get('activation_authorized', False) is not False
                or audit.get('release_authorized', False) is not False
                or audit['errors'] != [] or audit['stale_reviews'] != {} or audit['surfaces'] != 145
                or type(audit['open_surfaces']) is not int or audit['open_surfaces'] != 0
                or audit['open_campaigns'] != []):
            raise ValueError('Candidate archive requires the complete local review')
    # The archive verifier never imports production code from the archive.
    files = ('dos_default', 'dos_surface_reviews', 'dos_campaign_reviews', 'debugger', 'dos_migration', 'dos_tools', 'dos_session', 'freedos_runtime', 'cli',
             'qemu_machine', 'qemu_dos_process', 'z_controller', 'z_qemu', 'ida_dosbox',
             'dinopark_scenes', 'text_host')
    for relative in ['docs/DOS_QEMU_PARITY_WORK.json', *(f'src/fdisbull/{name}.py' for name in files)]:
        if (root / relative).read_bytes() != (coverage.ROOT / relative).read_bytes():
            raise ValueError('Candidate archive differs from the local source ' + relative)


def check_role(archive, pin, version, patches, *, candidate=False):
    with TemporaryDirectory(prefix='dos-archive-') as tmp:
        # Hash, inspect and unpack a single snapshot. Neither input is edited.
        snapshot = Path(tmp) / archive.name
        copyfile(archive, snapshot)
        with snapshot.open('rb') as stream:
            if (snapshot.stat().st_size != pin['size_bytes']
                    or file_digest(stream, 'sha256').hexdigest() != pin['sha256']):
                raise ValueError('Source archive differs from package receipt')
        dist.check_archive(snapshot)
        root = Path(tmp).resolve() / 'source'
        root.mkdir()
        _unpack(payloads.archive_payload(snapshot), 'fdisbull-' + version, root)
        for relative, value in patches.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(value)
        # Use the verifier from the trusted checkout, never execute an archive member.
        report = coverage.audit(root, require_current_reviews=True)
        if candidate:
            _candidate_archive(root, report)
            return dict(archive_sha256=pin['sha256'], release_authorized=False, activation_authorized=False, **report)
        if report.get('candidate_review') is not None or (root / 'src/fdisbull/data/dos-default-review.json').exists():
            raise ValueError('Local QEMU default archives require --candidate')
    if report['errors'] or report['stale_reviews'] or report['open_surfaces'] or report['open_campaigns']:
        raise ValueError(f'{archive.name} failed DOS review: ' + json.dumps({
            k: report[k] for k in ('errors', 'stale_reviews', 'open_surfaces', 'open_campaigns')
        }, sort_keys=True))
    return dict(archive_sha256=pin['sha256'], **report)


def verify(artifacts, receipt, commit, patch_root, *, candidate=False):
    contract = payloads.package_contract
    record = contract.loads(receipt.read_bytes())
    pins = contract.validate(record, commit)
    patches = references(patch_root)
    results = {role: check_role(artifacts / pins[role]['name'], pins[role], record['version'], patches, candidate=candidate)
               for role in ('sdist', 'tool')}
    return dict(format='fdisbull-dos-candidate-archives-1' if candidate else 'fdisbull-dos-source-archives-1',
                source_commit=commit, archives=results,
                external_references={k: sha256(v).hexdigest() for k, v in patches.items()},
                history_required=False, runtime_validation='not_run')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', action='store_true',
                        help='Require the local QEMU review without authorizing activation or release')
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--payloads', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--dosbox-patches', type=Path, required=True,
                        help='Directory containing headless-agent.patch and layers/headless-agent.patch')
    args = parser.parse_args()
    try:
        result = verify(args.artifacts, args.payloads, args.commit, args.dosbox_patches, candidate=args.candidate)
    except (BadZipFile, KeyError, OSError, TarError, TypeError, ValueError) as error:
        parser.exit(1, f'DOS archive check failed: {error}\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
