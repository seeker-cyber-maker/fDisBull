#!/usr/bin/env python3
"""Print a static DOS migration audit. Exit 1 for broken references or unknown selectors."""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import json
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


def doom_scope(name, test, profile):
    """Decision 2 covers paired tests only. A cross-engine save is not two independent halves."""
    if 'cross-engine' in name or 'crossload' in name:
        return 'cross-engine dependency, review separately'
    if 'dosbox' in profile.get('extends', []) and ('paired' in name or 'paired' in test['scope'].lower()):
        return 'QEMU half only for sunset, paired selector still includes DOSBox-X'
    return 'no paired exemption inferred'


def audit(root=ROOT, *, require_history=False):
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
    if campaigns != Counter(c['id'] for c in plan['required_campaigns']):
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
    for section in ('work_groups', 'required_campaigns', 'supporting_work'):
        for item in plan[section]:
            for name in item['existing_test_sets']:
                referenced[name].append(item['id'])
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
            doom[name] = dict(scope=doom_scope(name, test, profile), referenced_by=referenced.get(name, []))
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
    return dict(
        scope='Static argv references only. No collection, parameter ID, skip, runtime or parity checks. '
              'A restricted file may have no surviving cases. No qualifications or matrix changes.',
        unavailable_history=sorted(unavailable), history_required=require_history,
        surfaces=len(rows),
        open_surfaces=sum(row.get('qualification') != 'qualified' for row in rows.values()),
        omitted_qualification=sorted(key for key, row in rows.items() if 'qualification' not in row),
        open_campaigns=sorted(c['id'] for c in inventory['required_campaigns'] if c['qualification'] != 'qualified'),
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
    report = audit(require_history=parser.parse_args().require_history)
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(bool(report['errors']))
