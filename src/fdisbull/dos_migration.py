"""Inspectable migration coverage; selection never implies backend parity."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from importlib.resources import files
import json

from .dos_default import DEFAULT_DOS_BACKEND, REVIEWED_BASE


def _inventory():
    value = json.loads(files('fdisbull').joinpath('data/dos-migration.json').read_text())
    if value.get('format') != 'fdisbull-dosbox-qemu-migration-inventory-1':
        raise ValueError('Unknown DOS migration inventory')
    return value


def _package_root(name):
    """Find an installed package without importing the Player or launching a guest."""
    from importlib.util import find_spec
    from pathlib import Path
    spec = find_spec(name)
    if spec is None or not spec.origin or not spec.submodule_search_locations:
        raise ValueError('Missing reviewed package')
    file = Path(spec.origin)
    if file.name != '__init__.py' or list(spec.submodule_search_locations) != [str(file.parent)]:
        raise ValueError('Unexpected reviewed package layout')
    return file.parent


def _review_matches(review):
    """A past Windows run covers only the modules actually witnessed on that run."""
    import hashlib
    from importlib.machinery import PathFinder
    import re
    packages = review.get('modules')
    if (type(packages) is not dict or set(packages) != {'fdisbull', 'fdisbull_player', 'fdisbull_core'}
            or any(type(review.get(k)) is not str or not re.fullmatch(r'[0-9a-f]{%d}' % n, review[k])
                   for k, n in (('source_commit', 40), ('modules_sha256', 64), ('evidence_sha256', 64)))):
        return False
    hashes = {}
    try:
        for package, names in packages.items():
            if (type(names) is not list or '__init__' not in names
                    or not all(type(name) is str and name.isidentifier() for name in names)
                    or names != sorted(set(names))):
                return False
            root = _package_root(package)
            for name in names:
                path = root / (name + '.py')
                if path.is_symlink() or not path.is_file():
                    return False
                if name != '__init__':
                    spec = PathFinder.find_spec(f'{package}.{name}', [str(root)])
                    if spec is None or spec.origin != str(path):
                        return False
                hashes[f'{package}/{path.name}'] = hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ImportError, TypeError, ValueError):
        return False
    actual = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return actual == review['modules_sha256']


def migration_status(*, details=False, surface=None, slice=None):
    """Report source coverage and remaining gates without launching any backend.

    A slice's test list names required witnesses. Neither their presence nor a
    binary detected on the host turns an unqualified operation into a pass.
    """
    if type(details) is not bool:
        raise ValueError('details must be boolean')
    if surface is not None and (not isinstance(surface, str) or not surface):
        raise ValueError('surface must be an exact migration method or extra-surface ID')
    if slice is not None and (not isinstance(slice, str) or not slice):
        raise ValueError('slice must be a migration slice ID')
    manifest = deepcopy(_inventory())
    slices = {item['id']: item for item in manifest['slices']}
    if slice is not None and slice not in slices:
        raise ValueError('Unknown DOS migration slice: ' + slice)
    groups = {key: manifest[key] for key in ('rpc_methods', 'public_methods', 'extra_surfaces')}
    rows = [row for group in groups.values() for row in group]
    from . import dos_surface_reviews
    from .dos_campaign_reviews import (
        COMBINED_REVIEWS, WINDOWS, check_combined, check_programs, windows_resources_current,
    )
    from .dos_surface_reviews import (
        FALLBACK, GROUPS, REQUIRED_CAMPAIGNS, VENDOR_REVIEWS, check_fallback,
        check_surfaces, check_vendor, digest,
    )
    verified, errors, stale = check_surfaces(manifest)
    pending = []
    for row in rows:
        if row.get('method', row.get('id')) not in verified:
            # Older extra surfaces may omit this key. Expose the same
            # decision in filtered replies as in the global switch gate.
            row['qualification'] = 'unqualified'
            pending.append(row)
    # A claim is effective only after its own evidence validator accepts
    # it. A missing or duplicate row remains open even with identical labels.
    campaigns, reviews = [], {}
    declared = manifest.get('required_campaigns', ())
    for name in REQUIRED_CAMPAIGNS:
        rows_for_campaign = [c for c in declared if c.get('id') == name]
        if len(rows_for_campaign) != 1 or rows_for_campaign[0].get('qualification') != 'qualified':
            campaigns.append(name)
            continue
        item, = rows_for_campaign
        if name == WINDOWS:
            review = item.get('review')
            review = review if type(review) is dict else {}
            matches = (_review_matches(review)
                       and windows_resources_current(dos_surface_reviews, review, _package_root('fdisbull')))
            reviews[item['id']] = dict(source_commit=review.get('source_commit'),
                                       evidence_sha256=review.get('evidence_sha256'),
                                       implementation_matches=matches)
            if not matches:
                campaigns.append(name)
        elif name in (FALLBACK, dos_surface_reviews.PROGRAMS) or name in VENDOR_REVIEWS or name in COMBINED_REVIEWS:
            if name == dos_surface_reviews.PROGRAMS:
                status, reason = check_programs(dos_surface_reviews, manifest, verified)
            elif name in COMBINED_REVIEWS:
                status, reason = check_combined(dos_surface_reviews, manifest, verified, name)
            elif name == FALLBACK:
                status, reason = check_fallback(manifest, verified)
            else:
                status, reason = check_vendor(manifest, verified, name)
            if status == 'current':
                review = item['review']
                reviews[name] = dict(source_commit=review['source_commit'], evidence_sha256=digest(review),
                                     scope=review['scope'], differences=review['differences'],
                                     implementation_matches=True)
            else:
                reviews[name] = dict(implementation_matches=False, reason=reason)
                campaigns.append(name)
        else:
            reviews[name] = dict(implementation_matches=False, reason='no campaign review validator')
            campaigns.append(name)
    # Keep the inventory as reviewed. Its validators still determine the live
    # evidence counts, even though this local experiment cannot clear the gate.
    result = dict(format=manifest['format'], inventory_base=manifest['inventory_base'],
                  status='in_progress',
                  default_backend=DEFAULT_DOS_BACKEND, native_backend=manifest['native_backend'],
                  reviewed_default_backend=manifest['default_backend'],
                  default_candidate=dict(scope='new-com-mz-launches', reviewed_base=REVIEWED_BASE,
                                         release_authorized=False),
                  retained_fallback_backends=manifest['retained_fallback_backends'],
                  automatic_runtime_fallback=False, runtime_validation='not_run',
                  policy=manifest['policy'], qualification_notice=manifest['qualification_notice'],
                  inventory_counts={key: len(value) for key, value in groups.items()},
                  default_switch_gate=dict(eligible=False,
                      unqualified_surfaces=len(pending), unqualified_campaigns=campaigns,
                      action='Local evaluation only. No release or DOSBox removal is authorized.'),
                  dosbox_removal_permitted=False)
    if reviews:
        result['campaign_reviews'] = reviews
    if manifest.get('surface_reviews') or errors or stale:
        scopes = {}
        # Whole-slice queries include all their rows and witnesses. Limit
        # the accompanying review text to that slice. Exact method lookups
        # keep the same review index with or without a redundant slice.
        slice_methods = None
        if slice is not None and surface is None:
            slice_methods = {row.get('method', row.get('id')) for row in rows if row['slice'] == slice}
        for group, methods in GROUPS.items():
            if slice_methods is not None and slice_methods.isdisjoint(methods):
                continue
            if methods.keys() <= verified:
                proof = manifest['surface_reviews'][group]
                scopes[group] = dict(methods=sorted(methods), source_commit=proof['source_commit'],
                                     evidence_sha256=digest(proof), scope=proof['review']['scope'],
                                     differences=proof['differences'])
        result['surface_reviews'] = dict(current=sorted(verified), stale=stale, errors=errors, scopes=scopes)
    result['slices'] = []
    for identifier, item in slices.items():
        if slice is not None and identifier != slice:
            continue
        selected = [row for row in rows if row['slice'] == identifier]
        # A named surface needs only its own slice's witnesses and scope.
        # Keep the inventory and review counts above global.
        if surface is not None and not any(row.get('method', row.get('id')) == surface for row in selected):
            continue
        entry = {key: item[key] for key in ('id', 'order', 'title', 'status', 'depends_on', 'gate')}
        entry['surfaces'] = len(selected)
        entry['native_status'] = dict(Counter(row.get('current_status', row.get('status')) for row in selected))
        if details:
            entry.update(witness_tests=item['witness_tests'], scope_limits=item['scope_limits'])
        result['slices'].append(entry)
    if details or surface is not None or slice is not None:
        found = False
        for key, values in groups.items():
            selected = [row for row in values if (surface is None or row.get('method', row.get('id')) == surface)
                        and (slice is None or row['slice'] == slice)]
            result[key] = selected
            found |= bool(selected)
        if surface is not None and not found:
            raise ValueError('Unknown DOS migration surface for the selected slice: ' + surface)
    return result


def unavailable_operation(method):
    """Explain a missing native route without starting another emulator."""
    for row in _inventory()['public_methods']:
        if row['method'] == method:
            return (f'{method} is unavailable on qemu-dos; migration slice={row["slice"]}. '
                    'DOSBox remains explicitly selectable for its supported project inputs. '
                    'No fallback was launched; inspect dos-migration for the capability gap.')
    return f'{method} is unavailable on qemu-dos; no fallback was launched'
