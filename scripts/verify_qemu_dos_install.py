#!/usr/bin/env python3
"""Check the installed DOS migration profile in an offline client venv, without a guest."""
from __future__ import annotations

import argparse
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import BadZipFile


def _client():
    # Load the trusted sibling even under -I. Never execute the supplied archive.
    path = Path(__file__).resolve().with_name('qemu_dos_offline.py')
    spec = importlib.util.spec_from_file_location('qemu_dos_offline', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def check_gate(report):
    """Keep the scoped review, default selection and removal policy distinct."""
    gate = report['default_switch_gate']
    policy = report['policy']
    _require(report['default_backend'] == 'dosbox' and report['native_backend'] == 'qemu-dos'
             and report['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']
             and report['automatic_runtime_fallback'] is policy['automatic_runtime_fallback'] is False
             and report['dosbox_removal_permitted'] is policy['dosbox_retirement_allowed'] is False
             and policy['all_inventory_rows_required_before_default_switch'] is True,
             'Unexpected DOS selection, recovery or removal policy')
    _require(report['status'] == 'qualified' and report['runtime_validation'] == 'not_run'
             and gate['eligible'] is True and gate['unqualified_surfaces'] == 0
             and gate['unqualified_campaigns'] == [], 'Installed default review is incomplete')
    expected = {'public_methods': 85, 'rpc_methods': 37, 'extra_surfaces': 23}
    surfaces = report['surface_reviews']
    covered = [name for group in surfaces['scopes'].values() for name in group['methods']]
    _require(report['inventory_counts'] == expected and len(surfaces['scopes']) == 18
             and len(set(covered)) == len(covered) == sum(expected.values())
             and surfaces['current'] == sorted(covered)
             and surfaces['errors'] == [] and surfaces['stale'] == {},
             'Installed operation reviews differ')
    campaigns = report['campaign_reviews']
    _require(set(campaigns) == {
        'native-dos-program-and-tsr', 'qemm-and-protected-v86', 'desqview-task-switching',
        'real-game-comparison', 'windows-shared-core-regression', 'cold-restore-and-epoch',
        'dosbox-fallback-rehearsal',
    } and all(row['implementation_matches'] is True for row in campaigns.values()),
        'Installed campaign reviews differ')
    return dict(operations=len(covered), groups=len(surfaces['scopes']), campaigns=len(campaigns),
                default_backend=report['default_backend'], native_backend=report['native_backend'],
                eligible_for_review=True, dosbox_removal_permitted=False, automatic_runtime_fallback=False)


def _refuse(project, executable, directory, message, **options):
    try:
        session = project.debugger(executable, directory, **options)
    except ValueError as error:
        _require(str(error) == message, 'Unexpected DOS launch refusal')
    else:
        session.close()
        raise ValueError('Incomplete DOS launch succeeded')


def check_routes(root, mz):
    """Use real project admission and distinct pre-launch errors with no emulator binary."""
    from fdisbull.project import Project

    absent = root / 'no-emulator'
    routes = {}
    with patch.dict(os.environ, FDISBULL_TARGET_STORE=str(root / 'objects')):
        os.environ.pop('FDISBULL_FREEDOS_RUNTIME', None)
        for kind, name, data, loader in [('COM', 'EXIT.COM', bytes.fromhex('b8254ccd21'), {'image': 'com'}),
                                         ('MZ', 'KEY.EXE', mz, {})]:
            directory = root / kind
            directory.mkdir()
            program = directory / name
            program.write_bytes(data)
            database = root / (kind + '.fdb')
            with Project.create(database, program, **loader) as project:
                _require(project.meta['format'] == kind, 'Wrong DOS program format')
                # Legacy launch tokenizes the tail. Native launch passes raw CP437.
                for options in ({}, {'backend': 'dosbox'}):
                    _refuse(project, absent, directory, 'dos_arguments has invalid quoting',
                            dos_arguments='"unclosed', **options)
                _refuse(project, absent, directory,
                        'DOSBox/QEMU launch requires kernel and prepared initramfs; load native states after launch',
                        backend='dosbox-qemu')
                _refuse(project, absent, directory, 'DOS process boot/staging options require backend=qemu-dos',
                        freedos_runtime=str(root / 'unused'))
                _refuse(project, absent, directory, 'Select a FreeDOS runtime path or set FDISBULL_FREEDOS_RUNTIME',
                        backend='qemu-dos', dos_arguments='"unclosed')
            with Project(database) as reopened:
                _require(reopened.debug_runs()['runs'] == [], 'Refused launch created a debug run')
            routes[kind] = dict(legacy_tail_refusals=2, missing_bridge=True, implicit_native_refused=True,
                                missing_freedos=True, persisted_runs=0)
    return routes


def _cli_report(root):
    from fdisbull.output_limits import MAX_INLINE_BYTES

    env = {k: v for k, v in os.environ.items() if not k.startswith('FDISBULL_')}
    env.update(FDISBULL_MAX_OUTPUT_BYTES=str(MAX_INLINE_BYTES),
               FDISBULL_OUTPUT_ARTIFACT_DIR=str(root / 'artifacts'),
               FDISBULL_TARGET_STORE=str(root / 'objects'))
    output = subprocess.check_output([sys.executable, '-I', '-B', '-m', 'fdisbull', 'dos-migration'],
                                     cwd=root, env=env, timeout=60)
    return json.loads(output)


def verify(bundle, archive_sha256, commit, work_dir):
    client = _client()
    _require(client.digest(bundle) == archive_sha256, 'Offline client digest differs')
    manifest = client.unpack(bundle)
    _require(re.fullmatch('[0-9a-f]{40}', commit) and manifest['source_commit'] == commit,
             'Offline source revision differs')
    _require(client.digest(Path(client.__file__)) == manifest['code_sha256'], 'Offline client code differs')
    members = client.installed(bundle, manifest)
    from fdisbull import dos_migration

    app = Path(sysconfig.get_path('purelib')).resolve() / 'fdisbull'
    _require(Path(dos_migration.__file__).resolve() == app / 'dos_migration.py', 'Wrong installed application')
    report = dos_migration.migration_status()
    gate = check_gate(report)
    with TemporaryDirectory(prefix='dos-install-', dir=work_dir) as scratch:
        root = Path(scratch).resolve()
        cli = _cli_report(root)
        _require(cli['ok'] is True and cli['result'] == report, 'CLI and installed API disagree')
        routes = check_routes(root, client.executable())
    _require(client.digest(bundle) == archive_sha256, 'Offline client changed during verification')
    return dict(format='fdisbull-dos-install-check-1', source_commit=commit, archive_sha256=archive_sha256,
                verified_members=members, review=gate, routes=routes, runtime_validation='not_run',
                inventory_sha256=sha256((app / 'data/dos-migration.json').read_bytes()).hexdigest(),
                decisions_sha256=sha256((app / 'data/dos-review-decisions.json').read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, required=True)
    parser.add_argument('--archive-sha256', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--work-dir', type=Path, required=True, help='Existing private directory outside Git')
    args = parser.parse_args()
    try:
        result = verify(args.client, args.archive_sha256, args.commit, args.work_dir)
    except (BadZipFile, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'DOS install check failed: {error}\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
