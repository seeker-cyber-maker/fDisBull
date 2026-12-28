#!/usr/bin/env python3
"""Check the installed DOS migration profile in an offline client venv, without a guest."""
from __future__ import annotations

import argparse
import ast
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
    _require('default_candidate' not in report and report['default_backend'] == 'dosbox' and report['native_backend'] == 'qemu-dos'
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


REVIEWED_SOURCE = '25fd781157abf9141a66b1d94981dd20b99c6d37'
ASSESSMENT_COMMIT = '772d18d04a2e197a8c6f672409fe31d0042d8cd5'
ASSESSMENT_SHA256 = 'df2ff70bd4666025e0442ab32e5d932e7e448465c7c1278d659f36e3ac6199a0'
COUNTS = dict(public_methods=85, rpc_methods=37, extra_surfaces=23)


def candidate_identity():
    return dict(scope='new-com-mz-launches', reviewed_base=REVIEWED_BASE, reviewed_source=REVIEWED_SOURCE,
                assessment_commit=ASSESSMENT_COMMIT, assessment_sha256=ASSESSMENT_SHA256,
                previous_default_backend='dosbox', release_authorized=False)


def _pinned(app, relative, expected):
    path = app / relative
    _require(path.is_file() and path.resolve() == path, 'Missing or redirected ' + relative)
    data = path.read_bytes()
    _require(sha256(data).hexdigest() == expected, 'Changed ' + relative)
    return data


def candidate_evidence(app):
    """Check the installed or extracted data against the verifier checkout, without importing it."""
    trusted = Path(__file__).resolve().parents[1] / 'src/fdisbull/dos_candidate_review.py'
    source = trusted.read_bytes()
    _pinned(app, trusted.name, sha256(source).hexdigest())
    # Read the trusted verifier's own fixed pin. Never execute an archive module.
    pin, = [ast.literal_eval(n.value) for n in ast.parse(source).body
            if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'SOURCES_SHA256' for t in n.targets)]
    _pinned(app, 'data/dos-default-sources.json', pin)
    inventory = json.loads(_pinned(app, 'data/dos-migration.json', INVENTORY_SHA256))
    _pinned(app, 'data/dos-review-decisions.json', DECISIONS_SHA256)
    record = json.loads(_pinned(app, 'data/dos-default-review.json', ASSESSMENT_SHA256))
    groups, campaigns = record['groups'], record['campaigns']
    rows = [row for key in COUNTS for row in inventory[key]]
    _require(record['source'] == REVIEWED_SOURCE and len(groups) == 18 and len(campaigns) == 7
             and groups.keys() == inventory['surface_reviews'].keys()
             and campaigns.keys() == {c['id'] for c in inventory['required_campaigns']}
             and {k: len(inventory[k]) for k in COUNTS} == COUNTS
             and len(record['operations']) == len(rows) == 145,
             'Wrong candidate inventory')
    for row in rows:
        name = row.get('method', row.get('id'))
        _require(row['review_sha256'] == groups[record['operations'][name]['group']]['prior'],
                 'Different candidate operation owner')
    _require(all(r['status'] == 'qualified' and r['independent'] is True and r['holds'] == []
                 for r in (*groups.values(), *campaigns.values())), 'Incomplete independent decisions')
    return record


def check_candidate(report, app):
    """Require the live local review, keeping release and retirement separate."""
    record = candidate_evidence(app)
    gate, policy = report['default_switch_gate'], report['policy']
    _require(report.get('default_candidate') == candidate_identity()
             and report['default_candidate']['release_authorized'] is False
             and all(item.get(key, False) is False for item in (report, gate, policy)
                     for key in ('activation_authorized', 'release_authorized'))
             and report['default_backend'] == report['native_backend'] == report['reviewed_default_backend'] == 'qemu-dos'
             and report['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']
             and report['automatic_runtime_fallback'] is policy['automatic_runtime_fallback'] is False
             and report['dosbox_removal_permitted'] is policy['dosbox_retirement_allowed'] is False
             and policy['all_inventory_rows_required_before_default_switch'] is True,
             'Unexpected candidate selection or recovery policy')
    _require(report['status'] == 'qualified' and report['runtime_validation'] == 'not_run'
             and gate['eligible'] is True and type(gate['unqualified_surfaces']) is int
             and gate['unqualified_surfaces'] == 0 and gate['unqualified_campaigns'] == [],
             'Incomplete candidate review')
    surfaces, campaigns = report['surface_reviews'], report['campaign_reviews']
    scopes = surfaces['scopes']
    _require(report['inventory_counts'] == COUNTS and surfaces['current'] == sorted(record['operations'])
             and surfaces['stale'] == {} and surfaces['errors'] == []
             and set(scopes) == record['groups'].keys() and set(campaigns) == record['campaigns'].keys(),
             'Unexpected candidate review coverage')
    for key, scope in scopes.items():
        methods = sorted(n for n, row in record['operations'].items() if row['group'] == key)
        _require(scope['methods'] == methods, 'Incorrect candidate group ' + key)
    for key, row in campaigns.items():
        _require(row['implementation_matches'] is True, 'Stale campaign ' + key)
    for kind, summaries in (('groups', scopes), ('campaigns', campaigns)):
        for key, summary in summaries.items():
            _require(summary['source_commit'] == REVIEWED_SOURCE
                     and summary['evidence_sha256'] == record[kind][key]['evidence']
                     and summary.get('scope') == record[kind][key]['scope']
                     and summary.get('differences') == record[kind][key]['review'],
                     'Wrong source, scope or decision for ' + key)
    timings = record['measurements']['candidate_game_restores']
    _require(campaigns['cold-restore-and-epoch'].get('timing') == {
        k: timings[k] for k in ('ordinary', 'leveltime', 'sync_clock', 'sync_tick', 'clock_fields')
    }, 'Missing or changed candidate timing comparison')
    return dict(operations=145, groups=18, campaigns=7, open_operations=0, open_groups=0, open_campaigns=0,
                default_backend='qemu-dos', reviewed_default_backend='qemu-dos', reviewed_base=REVIEWED_BASE,
                reviewed_source=REVIEWED_SOURCE, assessment_commit=ASSESSMENT_COMMIT, assessment_sha256=ASSESSMENT_SHA256,
                eligible_for_review=True, release_authorized=False, activation_authorized=False,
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
                        help='Check the qualified local QEMU default without authorizing activation or release')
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
