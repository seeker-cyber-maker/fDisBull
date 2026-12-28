"""Inspectable migration coverage; selection never implies backend parity."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from importlib.resources import files
import json

from .dos_default import DEFAULT_DOS_BACKEND


def _inventory():
    value = json.loads(files('fdisbull').joinpath('data/dos-migration.json').read_text())
    if value.get('format') != 'fdisbull-dosbox-qemu-migration-inventory-1':
        raise ValueError('Unknown DOS migration inventory')
    return value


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
    from . import dos_campaign_reviews, dos_candidate_review, dos_surface_reviews

    proof = dos_candidate_review.evaluate(dos_surface_reviews, dos_campaign_reviews, manifest)
    verified = proof['verified']
    scopes = proof['scopes']
    campaigns = proof['campaigns']
    pending = [name for name in dos_surface_reviews.REQUIRED_CAMPAIGNS
               if not campaigns.get(name, {}).get('implementation_matches')]
    references = {method: scope['evidence_sha256'] for scope in scopes.values()
                  for method in scope['methods']}
    for row in rows:
        # Never attach a predecessor's decision to a current surface.
        name = row.get('method', row.get('id'))
        if name in verified:
            row.update(qualification='qualified', review_sha256=references[name])
        else:
            row['qualification'] = 'unqualified'
            row.pop('review_sha256', None)
    remaining = len(rows) - len(verified)
    eligible = (DEFAULT_DOS_BACKEND == 'qemu-dos' and len(rows) == 145 and remaining == 0
                and len(scopes) == 18 and not pending and not proof['errors'] and not proof['stale'])
    if slice is not None and surface is None:
        local = {row.get('method', row.get('id')) for row in rows if row['slice'] == slice}
        scopes = {name: item for name, item in scopes.items() if not local.isdisjoint(item['methods'])}
    policy = manifest['policy']
    policy.update(automatic_runtime_fallback=False, dosbox_retirement_allowed=False,
                  all_inventory_rows_required_before_default_switch=True)
    result = dict(format=manifest['format'], inventory_base=manifest['inventory_base'],
                  status='qualified' if eligible else 'in_progress',
                  default_backend=DEFAULT_DOS_BACKEND, native_backend=manifest['native_backend'],
                  reviewed_default_backend='qemu-dos' if eligible else manifest['default_backend'],
                  default_candidate=dos_candidate_review.identity(),
                  retained_fallback_backends=['dosbox', 'dosbox-qemu'],
                  automatic_runtime_fallback=False, runtime_validation='not_run',
                  policy=policy, qualification_notice=manifest['qualification_notice'],
                  inventory_counts={key: len(value) for key, value in groups.items()},
                  default_switch_gate=dict(eligible=eligible, unqualified_surfaces=remaining,
                      unqualified_campaigns=pending,
                      action='Local evaluation only. No release or DOSBox removal is authorized.'),
                  dosbox_removal_permitted=False,
                  campaign_reviews=campaigns,
                  surface_reviews=dict(current=sorted(verified), stale=proof['stale'],
                                       errors=proof['errors'], scopes=scopes))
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
