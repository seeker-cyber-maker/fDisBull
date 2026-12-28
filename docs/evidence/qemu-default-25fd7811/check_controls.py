"""Reproduce the local verifier's lookup and rejection tests. No guest files required."""

from __future__ import annotations

import io
import runpy
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace


def check(root):
    """Check the intact result first so a broken installation cannot count as a rejection."""
    path = root / 'scripts/verify_qemu_default_requalification.py'
    api = SimpleNamespace(**runpy.run_path(str(path)))
    report = api.load(api.checked(root, api.REPORT, api.REPORT_SHA256))
    inventory = api.load(root / api.LEDGER)
    plan = api.load(root / api.PLAN)
    result = api.inspect_review(root, report)
    if (
        result['operations'],
        result['groups'],
        result['campaigns'],
        result['verified_roles'],
        result['additional_isolated_cases'],
    ) != (145, 18, 7, 233, 26):
        raise AssertionError('Unexpected assessment coverage')

    for name, operation in report['operations'].items():
        item = api.explain(report, name, inventory)
        contract = item['inventory_contract']
        if (
            contract.get('method', contract.get('id')) != name
            or item['operation'] != operation
            or item['runs'].keys() != operation['direct'].keys()
            or item['group'] != operation['group']
        ):
            raise AssertionError(name)
    for entry in plan['work_groups'] + plan['required_campaigns']:
        name = entry['id']
        item = api.explain(report, name)
        decision = report['groups'].get(name) or report['campaigns'][name]
        if item['decision'] != decision or item['operations'].keys() != set(entry.get('surface_ids', [])):
            raise AssertionError(name)
    try:
        api.explain(report, 'missing-id')
    except ValueError:
        pass
    else:
        raise AssertionError('Accepted an unknown operation')

    rejected = []

    def reject(name, call):
        try:
            call()
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError(f'Accepted an invalid record for {name}')

    def change(name, edit):
        bad = deepcopy(report)
        edit(bad)
        reject(name, lambda: api.inspect_review(root, bad))

    change('wrong producer scope', lambda d: d.update(source='12345678' * 5))
    change('release permission', lambda d: d['policy'].update(release=True))
    change('unexpected automatic recovery', lambda d: d['policy'].update(automatic_fallback=True))
    change('retirement', lambda d: d['policy'].update(removal=True))
    change('missing API', lambda d: d['operations'].pop('execution.step'))
    change('operation contract', lambda d: d['operations']['execution.step'].update(contract='0' * 64))
    change(
        'unselected command',
        lambda d: d['operations']['execution.step'].update(
            direct={'trace-host': ['tests/unknown.py::test_foo']}
        ),
    )
    change('dropped source mirror', lambda d: d['roles']['qemm-edr-native'].remove('direct/source'))
    change(
        'different source mirror',
        lambda d: d['profiles']['qemm-edr-native']['direct/source'].update(normalized_imports='3' * 64),
    )
    change('unbound role', lambda d: d['profiles']['qemm-edr-native']['direct'].update(id='unknown-direct-a0'))
    change('lifetime count', lambda d: d['profiles']['counted-step-owned']['direct'].update(owners=6))
    change('missing campaign', lambda d: d['campaigns'].pop('cold-restore-and-epoch'))
    change('missing dependency', lambda d: d['groups']['hardware-driver-campaigns'].update(requires=[]))
    change('changed operation binding', lambda d: d['operations']['execution.step'].update(bindings='1' * 64))
    change(
        'unrelated decision',
        lambda d: d['groups']['trace-events'].update(
            evidence=d['campaigns']['windows-shared-core-regression']['evidence']
        ),
    )
    change(
        'moved measurement',
        lambda d: d['measurements']['_trace_outcomes'].update(group='hardware-driver-campaigns'),
    )
    change('lost failure', lambda d: d['earlier'].pop('checkpoint-alias-paired-layers-01'))
    change('lost stream', lambda d: d['measurements']['v86_current_services_and_ledgers'].update(servers=7))
    change(
        'incorrect root timing',
        lambda d: d['measurements']['vendor_profiles_desqview'].update(roots_at_launch=10),
    )
    change('unreviewed exception', lambda d: d['profiles']['macro-native']['stable'].update(limited_role=[]))
    change(
        'unmatched registration',
        lambda d: d['profiles']['checkpoint-snake-rpc-paired']['stable'].pop('paired_owners'),
    )
    change('prior approval', lambda d: d['campaigns']['desqview-task-switching'].update(prior='f' * 64))
    change(
        'different prior order',
        lambda d: next(iter(d['profiles']['core-native']['direct']['prior'].values())).update(nodes='0' * 64),
    )
    change('unknown owner', lambda d: d['measurements']['_trace_outcomes'].update(group='nonexistent'))
    change(
        'unguarded approval',
        lambda d: d['groups']['core-control'].update(
            status='qualified', independent=False, review='', holds=[]
        ),
    )
    change(
        'different Win16 observation',
        lambda d: d['support']['windows']['profiles']['win16'].update(delivered=[7, 8]),
    )
    change('missing console imports', lambda d: d['support']['console'].update(imports=0))
    change('missing Linux closure', lambda d: d['support']['linux_display'].update(cleanup=''))
    change('mismatched Linux wheels', lambda d: d['support']['linux_display'].update(wheels_sha256='0' * 64))
    change(
        'unreviewed host difference',
        lambda d: next(iter(d['profiles']['clock-input-host']['direct']['prior'].values()))['delta'].update(
            added=[]
        ),
    )
    change(
        'changed shared case',
        lambda d: d['profiles']['protected-doom-code-native']['direct'].update(selected_node='absent'),
    )

    # Keep the original receipt totals and node lists, but switch the two
    # historical builds. An order-only or count-only comparison would miss it.
    swapped = deepcopy(report)
    pair = swapped['profiles']['keyboard-client-paired']
    first, second = pair['stable'], pair['layers']
    if first['nodes'] != second['nodes']:
        raise AssertionError('Expected matching test lists in the two roles')
    first['prior'], second['prior'] = second['prior'], first['prior']
    reject('swapped prior roles', lambda: api.verify_prior(swapped, inventory, plan, None, {}, set()))

    def retime(name, cut, **values):
        bad = deepcopy(report)
        bad['measurements']['candidate_game_restores'][cut].update(values)
        reject(name, lambda: api.verify_game_timing(bad, inventory, None))

    retime('reversed clock delta', 'ordinary', final_ns=944512)
    retime('synchronous offset', 'sync_tick', peak_instructions=1)
    retime('changed BIOS observation', 'leveltime', arrival_bios_difference=1)

    def alter_control(name, edit):
        # Recompute the outer digest to exercise the underlying role checks.
        bad = deepcopy(report)
        proof = bad['support']['standalone']
        edit(proof)
        proof['evidence'] = api.digest(proof['payload'])
        reject(name, lambda: api.verify_independence(bad, None, root, True))

    alter_control('missing standalone approval', lambda p: p.update(independent=False, review=''))
    alter_control(
        'substituted isolation selection',
        lambda p: p['payload']['controls']['doom-qemu-only'].update(nodes='3' * 64),
    )
    alter_control(
        'unselected machine', lambda p: p['payload']['selected'].update({'doom-sync-pio-native': '1' * 64})
    )
    alter_control(
        'unexpected reference launch',
        lambda p: p['payload']['controls']['real-game-qemu-only']['children'].update(reference=1),
    )
    alter_control(
        'different stage',
        lambda p: p['payload']['controls']['doom-mouse-button-native'].update(origin='source'),
    )
    change('missing PATH control', lambda d: d['support'].pop('standalone'))
    reject('altered receipt', lambda: api.checked(root, api.REPORT, '0' * 64))
    skipped = b'<testsuite><testcase name="held" file="tests/a.py"><skipped/></testcase></testsuite>'
    reject('skipped node', lambda: api.xml_nodes(io.BytesIO(skipped)))
    if len(rejected) != 43 or len(set(rejected)) != len(rejected):
        raise AssertionError('Incomplete set of rejection tests')
    print(f'Checked 145 operation, 18 group and 7 campaign lookups. Rejected {len(rejected)} invalid inputs.')


if __name__ == '__main__':
    check(Path(__file__).resolve().parents[3])
