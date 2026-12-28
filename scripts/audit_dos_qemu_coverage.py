#!/usr/bin/env python3
"""Print a static DOS migration audit. Exit 1 for broken references or unknown selectors."""
from __future__ import annotations

import argparse
import ast
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
from collections import Counter, defaultdict
from importlib.machinery import PathFinder
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAN = 'docs/DOS_QEMU_PARITY_WORK.json'
DECISION = 'docs/DECISION_qemu-parity-gates-2026-12-07.md'


def selections(name, argv, errors):
    """Interpret only the checked-in pytest command forms, never execute them."""
    if argv[:3] != ['python', '-m', 'pytest']:
        errors.append(f'{name}: unexpected command')
        return [], []
    selected, excluded = [], []
    args = iter(argv[3:])
    for arg in args:
        if arg in ('-q', '-x', '--require-native', '--require-qemu-games') or arg.startswith('--maxfail='):
            continue
        negative = arg == '--deselect' or arg.startswith('--deselect=')
        if negative:
            arg = next(args, '') if arg == '--deselect' else arg.partition('=')[2]
        path = Path(arg.split('::')[0])
        if path.parts[:1] != ('tests',) or '..' in path.parts or path.suffix != '.py':
            errors.append(f'{name}: unsupported selector or option {arg!r}')
            return [], []
        (excluded if negative else selected).append(arg)
    if not selected:
        errors.append(f'{name}: no direct test selectors')
    return selected, excluded


def matches_node(path, node, *, prefix=False):
    """Check literal Python names without importing the test module."""
    tree = ast.parse(path.read_text())
    parts = node.partition('[')[0].split('::')
    for index, part in enumerate(parts):
        names = {child.name: child for child in tree.body
                 if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
        if prefix and index == len(parts) - 1 and '[' not in node:
            return any(name.startswith(part) for name in names)
        tree = names.get(part)
        if tree is None or (index != len(parts) - 1 and not isinstance(tree, ast.ClassDef)):
            return False
    return True


PAIRED_DOOM = 'QEMU half only for sunset, paired selector still includes DOSBox-X'


def _needs_dosbox(test, profiles):
    if '--require-native' in test['argv']:
        return True
    todo, seen = [test['environment_profile']], set()
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        seen.add(key)
        profile = profiles.get(key, {})
        if key == 'dosbox' or 'FDISBULL_DOSBOX' in profile.get('inputs', ()):
            return True
        todo.extend(profile.get('extends', ()))
    return False


def doom_scope(name, test, profiles):
    """Decision 2 covers paired tests only. A cross-engine save is not two independent halves."""
    if 'cross-engine' in name or 'crossload' in name:
        return 'cross-engine dependency, review separately'
    if _needs_dosbox(test, profiles) and re.search(r'\bpaired\b', name + ' ' + test.get('scope', '').lower()):
        return PAIRED_DOOM
    return 'no paired exemption inferred'


def _digest(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class StaleReview(ValueError):
    """Historical evidence no longer describes the current source or selection."""


def _windows_review(root, plan, declared, binding, validator, combined):
    """Check a previously reviewed run's scope. Never infer approval from test names."""
    review = declared['review']
    if (_digest(review) != binding['evidence_sha256'] or review['source_commit'] != binding['source_commit']
            or review['modules_sha256'] != binding['modules_sha256']):
        raise ValueError('ledger and evidence disagree')
    if _digest(binding) != combined.WINDOWS_BINDING_SHA256:
        raise ValueError('changed independent Windows review')
    if (_digest(declared['previous_review']) != review['prior_review_sha256']
            or _digest(declared['latest_evidence']) != review['superseded_evidence_sha256']):
        raise ValueError('earlier Windows records changed')
    if not combined.windows_resources_current(validator, binding, root / 'src/fdisbull'):
        raise StaleReview('changed Windows guest sources')
    roots = {'fdisbull': 'src', 'fdisbull_player': 'player', 'fdisbull_core': 'packages/fdisbull-core/src'}
    modules = binding['modules']
    if set(modules) != set(roots):
        raise ValueError('incomplete package set')
    hashes = {}
    for package, names in modules.items():
        if (type(names) is not list or '__init__' not in names or names != sorted(set(names))
                or any(type(n) is not str or not n.isidentifier() for n in names)):
            raise ValueError('invalid package member list')
        for name in names:
            rel = f'{package}/{name}.py'
            path = root / roots[package] / rel
            if path.resolve() != root.resolve() / roots[package] / rel or not path.is_file():
                raise StaleReview(f'missing or redirected source {rel}')
            if name != '__init__':
                spec = PathFinder.find_spec(f'{package}.{name}', [str(path.parent)])
                if spec is None or spec.origin != str(path):
                    raise StaleReview(f'shadowed source {rel}')
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    if _digest(hashes) != binding['modules_sha256']:
        raise StaleReview('shared code changed since the reviewed run')
    selections = ['windows-pe32', 'windows-win16']
    if declared['existing_test_sets'] != selections or sorted(review['profiles']) != selections:
        raise ValueError('changed Windows selections')
    for name in selections:
        observed = review['profiles'][name]
        selected = plan['test_sets'][name]
        config = plan['environment_profiles'][selected['environment_profile']]
        if (observed['argv'] != selected['argv'] or observed['settings'] != config['require']
                or set(observed['inputs']) != set(config['inputs'])):
            raise StaleReview(f'changed profile {name}')
        for rel, digest in observed['test_hashes'].items():
            path = root / rel
            if path.parent != root / 'tests' or path.suffix != '.py':
                raise ValueError(f'invalid test path {rel}')
            if (path.is_symlink() or not path.is_file()
                    or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
                raise StaleReview(f'changed test {rel}')
        if set(observed['test_hashes']) != {'tests/conftest.py', *selected['argv'][4:]}:
            raise ValueError(f'changed tests for {name}')


def _open_campaigns(root, inventory, plan, errors, stale, validator, verified):
    combined = _review_validator('dos_campaign_reviews')
    declarations = {c['id']: c for c in plan['required_campaigns']}
    pending = set()
    for item in inventory['required_campaigns']:
        name = item['id']
        declared = declarations.get(name, {})
        state = item.get('qualification', 'unqualified')
        if state != declared.get('qualification', 'unqualified'):
            errors.append(f'{name}: campaign qualification differs between inventory and plan')
            pending.add(name)
        elif state != 'qualified':
            pending.add(name)
            if name == 'windows-shared-core-regression' and (
                    'previous_review' in item or 'previous_review' in declared
                    or 'latest_evidence' in declared or 'latest_evidence_sha256' in item):
                prior = item.get('previous_review')
                if (not isinstance(prior, dict) or not isinstance(declared.get('previous_review'), dict)
                        or _digest(declared['previous_review']) != prior.get('evidence_sha256')
                        or not isinstance(declared.get('latest_evidence'), dict)
                        or _digest(declared['latest_evidence']) != item.get('latest_evidence_sha256')):
                    errors.append(f'{name}: reopened Windows evidence differs from inventory')
        elif name == 'windows-shared-core-regression':
            try:
                _windows_review(root, plan, declared, item['review'], validator, combined)
            except StaleReview as error:
                stale[name] = str(error)
                pending.add(name)
            except (KeyError, ValueError, TypeError, OSError, AttributeError) as error:
                errors.append(f'{name}: Windows review is invalid ({error})')
                pending.add(name)
        elif (name in (validator.FALLBACK, validator.PROGRAMS) or name in validator.VENDOR_REVIEWS
              or name in combined.COMBINED_REVIEWS):
            if name == validator.PROGRAMS:
                kind = 'program and TSR'
                status, reason = combined.check_programs(validator, inventory, verified, declaration=declared,
                                                         plan=plan, root=root)
            elif name in combined.COMBINED_REVIEWS:
                kind = 'combined campaign'
                status, reason = combined.check_combined(validator, inventory, verified, name, root=root,
                                                         declaration=declared, plan=plan)
            elif name == validator.FALLBACK:
                kind = 'local fallback'
                status, reason = validator.check_fallback(inventory, verified, declaration=declared, plan=plan)
            else:
                kind = 'vendor'
                status, reason = validator.check_vendor(inventory, verified, name, root=root,
                                                        declaration=declared, plan=plan)
            if status == 'stale':
                stale[name] = reason
                pending.add(name)
            elif status != 'current':
                errors.append(f'{name}: invalid {kind} review ({reason})')
                pending.add(name)
        else:
            errors.append(f'{name}: no campaign review validator')
            pending.add(name)
    return sorted(pending)


def _review_validator(module='dos_surface_reviews'):
    # Use this script's own validator, never import from a tree being audited.
    # The standalone command must also work without installing fDisBull.
    if module not in ('dos_surface_reviews', 'dos_campaign_reviews', 'dos_candidate_review'):
        raise ValueError('unexpected review module')
    spec = spec_from_file_location(module, ROOT / 'src/fdisbull' / (module + '.py'))
    validator = module_from_spec(spec)
    spec.loader.exec_module(validator)
    return validator


def audit(root=ROOT, *, require_history=False, require_current_reviews=False):
    root = root.resolve()
    plan = json.loads((root / PLAN).read_text())
    inventory = json.loads((root / plan['inventory']).read_text())
    entries = [row for key in ('rpc_methods', 'public_methods', 'extra_surfaces') for row in inventory[key]]
    rows = {row.get('method', row.get('id')): row for row in entries}
    errors = []
    if len(entries) != len(rows):
        errors.append('duplicate inventory identifier')
    counts = {key: len(inventory[key]) for key in ('rpc_methods', 'public_methods', 'extra_surfaces')}
    counts['total'] = len(entries)
    for field, value in counts.items():
        if 'coverage' in plan and plan['coverage'].get(field) != value:
            errors.append(f'{field}: declared coverage differs from inventory ({value})')
    campaigns = Counter(c['id'] for c in inventory['required_campaigns'])
    if (any(n != 1 for n in campaigns.values())
            or campaigns != Counter(c['id'] for c in plan['required_campaigns'])):
        errors.append('inventory/work plan campaign mismatch')
    groups = plan['work_groups']
    owners = Counter(key for group in groups for key in group['surface_ids'])
    for key in sorted(rows.keys() | owners.keys()):
        if key not in rows or owners[key] != 1:
            errors.append(f'{key}: inventory/work group mismatch ({owners[key]} groups)')

    witnesses = defaultdict(list)
    for item in inventory['slices']:
        for path in item['witness_tests']:
            witnesses[path].append(item['id'])
    for item in inventory['extra_surfaces']:
        for path in item.get('tests', []):
            witnesses[path].append(item['id'])
    files = set(witnesses) | {DECISION}
    files.update(path for group in groups for path in group['source_paths'])
    # Source archives include the plan but omit most historical evidence.
    unavailable = {ref for ref in plan['evidence_added_by_this_reconciliation']
                   if not (root / ref).is_file()}
    for campaign in plan['required_campaigns']:
        for ref in campaign.get('historical_records', []):
            if not (root / ref.partition('#')[0]).exists():
                unavailable.add(ref)
    if require_history:
        errors.extend(f'missing historical record: {ref}' for ref in sorted(unavailable))

    referenced = defaultdict(list)
    gates = set()
    for section in ('work_groups', 'required_campaigns', 'supporting_work'):
        for item in plan[section]:
            for name in item['existing_test_sets']:
                referenced[name].append(item['id'])
                if section != 'supporting_work':
                    gates.add(name)
                if name not in plan['test_sets']:
                    errors.append(f"{item['id']}: unknown test set {name}")

    direct, whole = set(), set()
    restricted, doom = {}, {}
    for name, test in plan['test_sets'].items():
        profile = plan['environment_profiles'].get(test['environment_profile'], {})
        if test['environment_profile'] not in plan['environment_profiles']:
            errors.append(f'{name}: unknown environment profile')
        if profile.get('controller_contract'):
            files.add(profile['controller_contract'])
        selected, excluded = selections(name, test['argv'], errors)
        if 'doom' in name or any('test_doom_' in arg for arg in selected):
            scope = doom_scope(name, test, plan['environment_profiles'])
            doom[name] = dict(scope=scope, referenced_by=referenced.get(name, []))
            if name in gates and scope == PAIRED_DOOM:
                errors.append(f'{name}: retired paired Doom selector in a sunset gate, select the QEMU case')
        if excluded or any('::' in arg for arg in selected):
            restricted[name] = dict(selected=selected, deselected_prefixes=excluded)
        for arg in selected + excluded:
            files.add(arg.split('::')[0])
        for prefix in excluded:
            path, _, node = prefix.partition('::')
            if not any(arg.startswith(prefix) or prefix.startswith(arg + '::')
                       or prefix.startswith(arg + '[') for arg in selected):
                errors.append(f'{name}: deselection outside selection {prefix}')
            elif node and (root / path).is_file():
                if not matches_node(root / path, node, prefix=True):
                    errors.append(f'{name}: no static name matches deselection {prefix}')
        for arg in selected:
            path, _, node = arg.partition('::')
            if not (root / path).is_file():
                continue
            if node and not matches_node(root / path, node):
                errors.append(f'{name}: cannot resolve static node {arg}')
                continue
            if arg.startswith(tuple(excluded)):
                continue
            if not node and not any(prefix.startswith(path + '::') for prefix in excluded):
                whole.add(path)
            direct.add(path)
    errors.extend(f'missing file: {path}' for path in sorted(files) if not (root / path).is_file())
    validator = _review_validator()
    identity = None
    if (plan.get('format') == 'fdisbull-dos-parity-work-1'
            or plan['inventory'] == 'src/fdisbull/data/dos-migration.json'
            or (root / 'src/fdisbull/dos_candidate_review.py').exists()):
        # Even when the assessment is absent or damaged, never downgrade
        # a candidate to the predecessor's DOSBox review.
        candidate = _review_validator('dos_candidate_review')
        identity = candidate.identity()
        proof = candidate.evaluate(validator, _review_validator('dos_campaign_reviews'),
                                   inventory, root=root, plan=plan)
        verified, stale = proof['verified'], proof['stale']
        errors.extend(proof['errors'])
        pending = sorted(name for name in validator.REQUIRED_CAMPAIGNS
                         if not proof['campaigns'].get(name, {}).get('implementation_matches'))
    else:
        verified, issues, stale = validator.check_surfaces(inventory, root=root, plan=plan)
        errors.extend(issues)
        pending = _open_campaigns(root, inventory, plan, errors, stale, validator, verified)
    if inventory.get('format') == 'fdisbull-dosbox-qemu-migration-inventory-1':
        missing = {name for name in validator.REQUIRED_CAMPAIGNS if campaigns[name] != 1}
        pending = sorted(set(pending) | missing)
    if require_current_reviews:
        errors.extend(f'{name}: stale review ({why})' for name, why in stale.items())
    return dict(
        scope='Static argv references and review identities only. No collection, runtime execution or new parity decisions. '
              'A restricted file may have no surviving cases. No qualifications or matrix changes.',
        unavailable_history=sorted(unavailable), history_required=require_history,
        surfaces=len(rows), candidate_review=identity,
        open_surfaces=len(rows) - len(verified),
        omitted_qualification=sorted(key for key, row in rows.items() if 'qualification' not in row),
        open_campaigns=pending, stale_reviews=stale,
        test_sets=len(plan['test_sets']), witness_files=len(witnesses), directly_named_files=len(direct),
        separate_controllers={name: profile['controller_contract']
                              for name, profile in plan['environment_profiles'].items()
                              if 'controller_contract' in profile},
        witnesses_without_direct_selection={path: witnesses[path] for path in sorted(witnesses.keys() - direct)},
        witnesses_only_restricted=sorted((witnesses.keys() & direct) - whole),
        restricted_sets=restricted, unreferenced_sets=sorted(plan['test_sets'].keys() - referenced.keys()),
        decision=DECISION, doom_sets=doom, errors=errors,
        doom_scope_basis='Decision 2 only for DOSBox-dependent sets explicitly described as paired. '
                         'Keep the entire matrix per decision 3. No standalone native selector implied.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-history', action='store_true',
                        help='Fail on missing historical evidence in a full checkout.')
    parser.add_argument('--require-current-reviews', action='store_true',
                        help='Fail if a reviewed surface or campaign no longer matches the current sources or tests.')
    options = parser.parse_args()
    report = audit(require_history=options.require_history, require_current_reviews=options.require_current_reviews)
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(bool(report['errors']))
