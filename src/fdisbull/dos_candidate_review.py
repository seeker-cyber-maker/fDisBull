"""Local QEMU-default decisions for the unchanged DOS launch implementation.

The historical ledger is the contract, not an approval of a different default.
The candidate has its own immutable decisions and a per-file index of the
implementation, tests, guests and integration changes covered by those decisions.
This module also runs in the trusted source auditor, without importing its target.
"""
from __future__ import annotations

from collections import Counter
from functools import cache
import hashlib
import json
from pathlib import Path

SOURCE = '25fd781157abf9141a66b1d94981dd20b99c6d37'
TREE = 'a41e06135298bdcfd0e1860252700099f1c18286'
ASSESSMENT = '772d18d04a2e197a8c6f672409fe31d0042d8cd5'
REVIEWED_BASE = '291f11df54fec361d86d6212fd78b4bb7c896ce9'
REPORT_SHA256 = 'df2ff70bd4666025e0442ab32e5d932e7e448465c7c1278d659f36e3ac6199a0'
SOURCES_SHA256 = '221451cd03448e35215e8695cf9bb1718a2fc0d1ad6fe190370ab397fb6c46f7'
INVENTORY_DIGEST = 'bc37697992298ba607d6b3e7fd23a7151d551ceb33f6c890211b0f3e9b13c699'
PLAN_DIGEST = '688f093c89a170bbe8ccbd5408cb285af99a987c22f76bff1c9e2538bb6555b7'
SECTIONS = ('public_methods', 'rpc_methods', 'extra_surfaces')


def identity():
    """Provenance and authorization are independent from live eligibility."""
    return dict(scope='new-com-mz-launches', reviewed_base=REVIEWED_BASE,
                reviewed_source=SOURCE, assessment_commit=ASSESSMENT,
                assessment_sha256=REPORT_SHA256, previous_default_backend='dosbox',
                release_authorized=False)


def _pinned(package, name, expected):
    path = package / 'data' / name
    if path.resolve() != path or not path.is_file():
        raise ValueError('missing or redirected ' + name)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('changed ' + name)
    return json.loads(raw)


def _reader_identity(api, package, index):
    # The source index and this reader identify one another. Only the one
    # literal containing the index digest is excluded from the reader hash.
    path = package / 'dos_candidate_review.py'
    api._current(path.is_file() and path.resolve() == path, 'missing or redirected candidate reader')
    raw = path.read_bytes()
    pin = f"SOURCES_SHA256 = '{SOURCES_SHA256}'".encode('ascii')
    api._current(raw.count(pin) == 1 and hashlib.sha256(raw.replace(pin, b'SOURCES_SHA256')).hexdigest()
                 == index['reader_sha256'], 'changed candidate reader')
    return hashlib.sha256(raw).hexdigest()


def _sources(api, package, index, root, stale):
    """Read each file at most once per request. Never cache across requests."""
    read = cache(api._file)
    scopes = index['scopes']
    reader = 'fdisbull/dos_candidate_review.py'
    modules = {reader: _reader_identity(api, package, index)}
    by_scope = {reader: index['selections'].keys()}
    for path, (expected, number) in index['files'].items():
        owners = scopes[number]
        # A small reviewed integration delta is recorded separately. The
        # original hash stays available to the historical replay tool.
        expected = index['integration'].get(path, expected)
        for pkg, prefix in api.ROOTS.items():
            relative = path.removeprefix(prefix + '/')
            if relative.startswith(pkg + '/') and relative.count('/') == 1 and relative.endswith('.py'):
                modules[relative] = expected
                by_scope[relative] = owners
                break
        else:
            if root is None and not path.startswith('src/fdisbull/'):
                continue
            try:
                observed = read(root, path) if root is not None else read(package, path.removeprefix('src/fdisbull/'))
                api._current(observed == expected, 'changed ' + path)
            except (OSError, api.StaleReview):
                for name in owners:
                    stale.setdefault(name, 'changed or missing ' + path)

    def check(selected):
        # Reuse the existing checks for package roots, shadow modules, loaded
        # origins, symlinks, and the exact bytes of each selected module.
        parts = {name: [] for name in api.ROOTS}
        for path in sorted(selected):
            pkg, filename = path.split('/')
            parts[pkg].append(filename[:-3])
        try:
            return api.module_digest(parts, root, read=read) == api.digest(selected)
        except (AttributeError, ImportError, OSError, ValueError):
            return False

    # Fast path for an intact installation. If an origin or byte changed,
    # localize the failure before propagating it through the decision graph.
    if not check(modules):
        changed = {name for name in index['selections']
                   if not check({path: pin for path, pin in modules.items() if name in by_scope[path]})}
        for name in changed or index['selections']:
            stale.setdefault(name, 'changed implementation or package origin')


def _verify_decisions(api, combined, ledger, review, index, plan):
    """Rebuild each independent decision from its original named inputs."""
    require, digest = api._check, api.digest
    groups, campaigns = review['groups'], review['campaigns']
    require(review['format'] == 'fdisbull-qemu-default-local-review-1'
            and review['source'] == index['source'] == SOURCE and review['tree'] == index['tree'] == TREE
            and index['format'] == 'fdisbull-qemu-default-sources-1' and index['report'] == REPORT_SHA256,
            'wrong default review source')
    require(review['policy'] == dict(default='qemu-dos', reviewed_parent='dosbox',
            explicit_recovery=['dosbox', 'dosbox-qemu'], automatic_fallback=False, release=False, removal=False),
            'unexpected recovery or release policy')
    require(Counter(c['id'] for c in ledger['required_campaigns']) == Counter(api.REQUIRED_CAMPAIGNS),
            'campaign inventory must list each required campaign exactly once')
    require(digest(ledger) == INVENTORY_DIGEST, 'changed historical DOS inventory')
    prior = {**ledger['surface_reviews'], **{c['id']: c['review'] for c in ledger['required_campaigns']}}
    decisions = {**groups, **campaigns}
    require(groups.keys() == api.GROUPS.keys() and len(groups) == 18
            and campaigns.keys() == set(api.REQUIRED_CAMPAIGNS) and len(campaigns) == 7
            and decisions.keys() == index['selections'].keys() == prior.keys(), 'incomplete review inventory')
    if plan is not None:
        require(digest(plan) == PLAN_DIGEST, 'changed candidate plan, tests or input profiles')
        declared = {g['id']: g for g in plan['work_groups'] + plan['required_campaigns']}
        for name, row in decisions.items():
            require(row['selection'] == digest(declared[name])
                    and declared[name]['existing_test_sets'] == index['selections'][name],
                    'changed selection for ' + name)

    operations = review['operations']
    owners = {method: name for name, methods in api.GROUPS.items() for method in methods}
    require(len(owners) == len(operations) == 145 and owners.keys() == operations.keys(),
            'changed operation inventory')
    for section in SECTIONS:
        for row in ledger[section]:
            method = row.get('method', row.get('id'))
            record = operations[method]
            require(record['group'] == owners[method] and record['contract'] == api.contract(row)
                    and record['asserted_cases'] > 0 and record['observed_variants'] > 0 and record['direct'],
                    'missing operation contract or cases for ' + method)

    profiles = review['profiles']
    require(profiles.keys() == review['roles'].keys() and len(profiles) == 192
            and sum(map(len, profiles.values())) == 233
            and all(set(review['roles'][k]) == roles.keys() for k, roles in profiles.items()),
            'missing candidate role')
    profile_pins = {k: digest(v) for k, v in profiles.items()}
    for name, row in decisions.items():
        outcomes = {k: v for k, v in review['measurements'].items() if v['group'] == name}
        require(row['independent'] is True and row['status'] == 'qualified' and row['review'].strip()
                and not row['holds'] and outcomes and row['outcomes'] == sorted(outcomes)
                and row['prior'] == digest(prior[name]) and set(row['requires']) <= decisions.keys(),
                'missing or substituted independent decision for ' + name)
        binding = dict(source=SOURCE, tree=TREE, plan=review['plan'], selection=row['selection'],
                       scope=row['scope'], requires=row['requires'], measurements=outcomes, prior=row['prior'],
                       profiles={label: profile_pins[label] for label in index['selections'][name]},
                       operations={method: digest(operations[method]) for method in api.GROUPS.get(name, {})})
        require(digest(binding) == row['evidence'], 'changed decision inputs for ' + name)

    standalone = review['support']['standalone']
    require(standalone['independent'] is True and standalone['review'] and standalone['payload']['tests'] == 26
            and standalone['evidence'] == digest(standalone['payload']), 'missing independent game controls')
    for name in (combined.COLD, combined.GAMES):
        combined._restores(api, prior[name])
    combined.check_candidate_timing(api, review['measurements']['candidate_game_restores'])
    return decisions


def evaluate(api, combined, ledger, *, root=None, plan=None):
    """Compute live qualification for the installed packages or an explicit source root."""
    stale, errors, decisions = {}, [], {}
    # Profile groups are registered only when their decision pins load.
    # Keep their names visible even if the registry was missing at import.
    groups = dict(api.GROUPS, **api.PROFILE_METHODS)
    all_names = (*groups, *api.REQUIRED_CAMPAIGNS)
    package = Path(__file__).parent if root is None else root / 'src/fdisbull'
    try:
        review = _pinned(package, 'dos-default-review.json', REPORT_SHA256)
        index = _pinned(package, 'dos-default-sources.json', SOURCES_SHA256)
        decisions = _verify_decisions(api, combined, ledger, review, index, plan)
        api._check(api._file(package, 'data/dos-migration.json') == review['inventory'],
                   'changed packaged inventory')
        if root is not None:
            api._check(api._file(root, 'docs/DOS_QEMU_PARITY_WORK.json') == review['plan'], 'changed plan')
            api._current(api._file(package, 'dos_candidate_review.py') ==
                         api._file(Path(__file__).parent, 'dos_candidate_review.py'), 'different candidate reader')
        _sources(api, package, index, root, stale)
    except (AttributeError, ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        reason = str(error) if isinstance(error, ValueError) else 'incomplete candidate evidence'
        errors.append(reason)
        stale = dict.fromkeys(all_names, reason)

    # Dependencies can refer to one another. Start with every directly
    # checked result and remove dependents until the remaining set is closed.
    while True:
        blocked = {k: 'reopened ' + dep for k, row in decisions.items() if k not in stale
                   for dep in row['requires'] if dep in stale}
        if not blocked:
            break
        stale.update(blocked)
    scopes, campaigns, verified = {}, {}, set()
    for name in all_names:
        if name in stale:
            if name in api.REQUIRED_CAMPAIGNS:
                campaigns[name] = dict(implementation_matches=False, reason=stale[name])
            continue
        row = decisions[name]
        summary = dict(source_commit=SOURCE, evidence_sha256=row['evidence'], scope=row['scope'],
                       differences=row['review'])
        if name in api.GROUPS:
            methods = sorted(api.GROUPS[name])
            scopes[name] = dict(summary, methods=methods)
            verified.update(methods)
        else:
            campaigns[name] = dict(summary, implementation_matches=True)
    if combined.COLD not in stale:
        timing = review['measurements']['candidate_game_restores']
        campaigns[combined.COLD]['timing'] = {k: timing[k] for k in (
            'ordinary', 'leveltime', 'sync_clock', 'sync_tick', 'clock_fields')}
    return dict(verified=verified, scopes=scopes, campaigns=campaigns, errors=errors, stale=stale)
