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


REVIEWED_BASE = '291f11df54fec361d86d6212fd78b4bb7c896ce9'
INVENTORY_SHA256 = '478bbb79ab7eed89c136a8a02eca27351281e86e5b5167de329971209a2ffa51'
DECISIONS_SHA256 = '4bb4f9b526a00af466da04e53c2157de37e1ebdd579cd6a23a116c1c51c9d0d2'


def reviewed_names(app):
    """Verify both decision inputs against the unchanged parent of the candidate."""
    inventory = (app / 'data/dos-migration.json').read_bytes()
    decisions = (app / 'data/dos-review-decisions.json').read_bytes()
    _require(sha256(inventory).hexdigest() == INVENTORY_SHA256
             and sha256(decisions).hexdigest() == DECISIONS_SHA256, 'Reviewed inventory or decisions changed')
    ledger = json.loads(inventory)
    return set(ledger['surface_reviews']), {item['id']: item['review'] for item in ledger['required_campaigns']}


def check_candidate(report, app):
    """Verify a deliberately unqualified local candidate. Never grant review credit."""
    groups, reviewed = reviewed_names(app)
    names = set(reviewed)
    windows = 'windows-shared-core-regression'
    gate, policy = report['default_switch_gate'], report['policy']
    _require(report['default_candidate'] == dict(scope='new-com-mz-launches', reviewed_base=REVIEWED_BASE,
                                                 release_authorized=False)
             and report['default_candidate']['release_authorized'] is False
             and report['default_backend'] == report['native_backend'] == 'qemu-dos'
             and report['reviewed_default_backend'] == 'dosbox'
             and report['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']
             and report['automatic_runtime_fallback'] is policy['automatic_runtime_fallback'] is False
             and report['dosbox_removal_permitted'] is policy['dosbox_retirement_allowed'] is False
             and policy['all_inventory_rows_required_before_default_switch'] is True,
             'Unexpected candidate selection or recovery policy')
    _require(report['status'] == 'in_progress' and report['runtime_validation'] == 'not_run'
             and gate['eligible'] is False and gate['unqualified_surfaces'] == 145
             and sorted(gate['unqualified_campaigns']) == sorted(names),
             'Unexpected candidate review status')
    surfaces, campaigns = report['surface_reviews'], report['campaign_reviews']
    _require(report['inventory_counts'] == dict(public_methods=85, rpc_methods=37, extra_surfaces=23)
             and surfaces['current'] == [] and surfaces['scopes'] == {} and surfaces['errors'] == []
             and surfaces['stale'] == dict.fromkeys(groups, 'changed implementation')
             and set(campaigns) == names
             and all(row['implementation_matches'] is False for row in campaigns.values())
             and all(campaigns[key].get('reason') for key in names - {windows})
             and all(campaigns[windows][key] == reviewed[windows][key]
                     for key in ('source_commit', 'evidence_sha256')),
             'Unexpected candidate review evidence')
    return dict(open_operations=145, open_groups=len(groups), open_campaigns=len(names),
                default_backend='qemu-dos', reviewed_default_backend='dosbox', reviewed_base=REVIEWED_BASE,
                eligible_for_review=False, release_authorized=False,
                automatic_runtime_fallback=False, dosbox_removal_permitted=False)


def _candidate_refusal(project, executable, directory, expected):
    try:
        session = project.debugger(executable, directory, dos_arguments='"unclosed')
    except ValueError as error:
        _require(str(error).startswith('Local qemu-dos default unavailable.')
                 and expected in str(error) and '--backend dosbox' in str(error),
                 'Wrong candidate launch refusal')
    else:
        session.close()
        raise ValueError('Implicit DOS launch succeeded without a reviewed executable')


def _refuse(project, executable, directory, message, **options):
    try:
        session = project.debugger(executable, directory, **options)
    except ValueError as error:
        _require(str(error) == message, 'Unexpected DOS launch refusal')
    else:
        session.close()
        raise ValueError('Incomplete DOS launch succeeded')


def check_routes(root, mz, *, candidate=False):
    """Use real project admission and distinct pre-launch errors with no emulator binary."""
    from fdisbull.project import Project

    absent = root / 'no-emulator'
    routes = {}
    with patch.dict(os.environ, FDISBULL_TARGET_STORE=str(root / 'objects')):
        os.environ.pop('FDISBULL_FREEDOS_RUNTIME', None)
        os.environ.pop('FDISBULL_QEMU_DOS', None)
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
                if candidate:
                    _candidate_refusal(project, None, directory, 'set FDISBULL_QEMU_DOS')
                    _candidate_refusal(project, absent, directory, 'requires an executable file')
                for options in ([{'backend': 'dosbox'}] if candidate else [{}, {'backend': 'dosbox'}]):
                    _refuse(project, absent, directory, 'dos_arguments has invalid quoting',
                            dos_arguments='"unclosed', **options)
                _refuse(project, absent, directory,
                        'DOSBox/QEMU launch requires kernel and prepared initramfs; load native states after launch',
                        backend='dosbox-qemu')
                _refuse(project, absent, directory, 'DOS process boot/staging options require backend=qemu-dos',
                        freedos_runtime=str(root / 'unused'), backend='dosbox' if candidate else None)
                _refuse(project, absent, directory, 'Select a FreeDOS runtime path or set FDISBULL_FREEDOS_RUNTIME',
                        backend='qemu-dos', dos_arguments='"unclosed')
            with Project(database) as reopened:
                _require(reopened.debug_runs()['runs'] == [], 'Refused launch created a debug run')
            routes[kind] = dict(legacy_tail_refusals=1 if candidate else 2, missing_bridge=True, implicit_native_refused=True,
                                missing_freedos=True, persisted_runs=0)
            if candidate:
                routes[kind]['default_refusals'] = 2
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


def verify(bundle, archive_sha256, commit, work_dir, *, candidate=False):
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
    gate = check_candidate(report, app) if candidate else check_gate(report)
    with TemporaryDirectory(prefix='dos-install-', dir=work_dir) as scratch:
        root = Path(scratch).resolve()
        cli = _cli_report(root)
        _require(cli['ok'] is True and cli['result'] == report, 'CLI and installed API disagree')
        routes = check_routes(root, client.executable(), candidate=candidate)
    _require(client.digest(bundle) == archive_sha256, 'Offline client changed during verification')
    return dict(format='fdisbull-dos-candidate-check-1' if candidate else 'fdisbull-dos-install-check-1',
                source_commit=commit, archive_sha256=archive_sha256,
                verified_members=members, review=gate, routes=routes, runtime_validation='not_run',
                inventory_sha256=sha256((app / 'data/dos-migration.json').read_bytes()).hexdigest(),
                decisions_sha256=sha256((app / 'data/dos-review-decisions.json').read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', action='store_true',
                        help='Check the unqualified local QEMU default candidate with reopened reviews')
    parser.add_argument('--client', type=Path, required=True)
    parser.add_argument('--archive-sha256', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--work-dir', type=Path, required=True, help='Existing private directory outside Git')
    args = parser.parse_args()
    try:
        result = verify(args.client, args.archive_sha256, args.commit, args.work_dir, candidate=args.candidate)
    except (BadZipFile, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'DOS install check failed: {error}\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
