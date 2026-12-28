"""Check the archived local DOS assessment without starting a guest or changing policy."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

SOURCE = '25fd781157abf9141a66b1d94981dd20b99c6d37'
TREE = 'a41e06135298bdcfd0e1860252700099f1c18286'
PLAN = 'docs/DOS_QEMU_PARITY_WORK.json'
LEDGER = 'src/fdisbull/data/dos-migration.json'
REPORT = 'src/fdisbull/data/dos-default-review.json'
REPORT_SHA256 = 'df2ff70bd4666025e0442ab32e5d932e7e448465c7c1278d659f36e3ac6199a0'
ADDITIONS = (REPORT, 'docs/DOS_QEMU_DEFAULT_REQUALIFICATION.md',
             'scripts/verify_qemu_default_requalification.py',
             'docs/evidence/qemu-default-25fd7811/check_controls.py',
             'src/fdisbull/dos_candidate_review.py', 'src/fdisbull/data/dos-default-sources.json',
             'README.md', 'docs/AGENT_QUICKSTART.md', 'docs/DOSBOX_QEMU_CAPABILITY_INVENTORY.md',
             'docs/DOS_QEMU_DEFAULT_CANDIDATE.md', 'docs/DOS_QEMU_HANDOFF.md',
             'docs/DOS_QEMU_MIGRATION.md', 'docs/QEMU_DOS_OFFLINE.md',
             'src/fdisbull/skills/fdisbull-investigate/references/dos-qemu-input-display.md',
             'src/fdisbull/skills/fdisbull-investigate/references/dos-qemu-migration.md')
ASSESSMENT = '772d18d04a2e197a8c6f672409fe31d0042d8cd5'
# The source selection includes 192 names and 233 required roles. The role
# table distinguishes both image orders, the separate PSE control, stable
# and layers builds, and all 11 checkout / installation comparisons.
ROLE_SHA256 = 'd9af8d8cb41d94359ade1cac978efce3882793e5617517c2dfac9e8c89522cc9'
DELTA_SHA256 = {
    'movement-native': '7f6f3a94a734d28a7c5ae0e083e7e290738ae42d4c4b278ed5bb6ad75004e8b7',
    'consumers-host': '6041af4f27d710b9f32d4e7a8e268465efd4dca15de0a2b4e2b5a2fc2574c9b9',
    'clock-input-host': 'f81459f7d131638b23026cbfdd03a7135b6f65a7cf7beb8e3471a0875ae7fadd',
    'consumer-delivery-host': '70cea8886adaa43bf8e90508f5a105c14c63103715b90a872820668f12e327fb',
    'inventory-and-public-host': '63a9cb2ad316c46b9a5a70ef944d309e76cfe3118d45fe84fe04379f1b4c1a39',
    'z-controller-host': '3118d45dc4e9f54a3d0861c2a895611eddbd84fbe2575bb0e138430846cf9dfa',
}
LIMITED_PROFILES = {
    'appkit-window-native-direct-01': (
        'b072917a48077cf5cf2213b63d2efc07c53253a146d9fa1e361ac4cbb6ca0280',
        'interpreter_gap', 'Three isolated Python pipe probes cover EOF, timeout and cancellation. They ignore the interpreter observer.'),
    'real-game-qemu-only-direct-01': (
        'b688375993a86ab476705d932dbb7c4339b0498eb2b9b225d4c93ff72e9fa61b',
        'interpreter_gap,separate_spawn_group',
        'The isolated Five Dice producer and receiver checked their own package identities and cleanup. Their two receipt hashes remain. Separate worker import logs and full owner documents were not retained.'),
    'consumers-host-layers-wheel04': (
        '1c022fd82aa272aa919275eeccdc50e11c354d29a9b0dec222732faa8f180bb7',
        'interpreter_gap',
        'Two isolated Python probes disable site startup. The Player child loaded the five expected files from the staged wheel.'),
    'runtime-scene-act-host-layers-wheel03': (
        '994f01a879162ac27ba280b437e5efb0f2e63057b2d461e03d83057b81438fee',
        'interpreter_gap',
        'Thirteen CLI launches explicitly use checkout paths. Only the parent and three version probes report interpreter imports.'),
    'core-native-direct-proof02': (
        '0a2ed8d88b910f4649d891f434e81fa8d2b833b08585e05b31bf5eb7b916bacd',
        'interpreter_gap', 'Three Python identity probes and one deliberately stopped authored stand-in.'),
    'macro-native-stable-proof02': (
        'c463b5f984d8f67f3645331500cfbc5471bc6f45c5197756cf6da682cadc6bf5',
        'reference_not_observed', 'Native macro tests use QEMU alone. The stable input was configured only.'),
}
SYSTEM_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'
DICE_RUNS = ('real-game-qemu-only-direct-01', 'real-game-qemu-only-direct-standalone')
CONTROL_LABELS = ('real-game-qemu-only', 'doom-mouse-button-native', 'doom-qemu-only')
ISOLATED_LABELS = ('doom-existing-saves-native', 'doom-fresh-process-checkpoint-native',
                   'doom-qemu-pistol-guest-exit-native', 'doom-leveltime-checkpoint-native', 'doom-sync-pio-native')
GUARDED = {'guarded-02/checkpoint': (2, 4), 'guarded-02/wait': (10, 11),
           'guarded-02/action': (2, 2), 'guarded-02/frame': (1, 1), 'counted-live': (5, 5)}
ANCHOR = {'debug-save-state': 'state_anchor', 'debug-load-anchor-stone': 'state_anchor',
          'debug-load-state': 'anchor_state', 'debug-save-anchor-stone': 'anchor_state'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(data):
    return sha(json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def load(path):
    require(path.is_file() and path.resolve() == path, f'Missing or linked evidence file {path.name}')
    return json.loads(path.read_bytes())


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def _integration(root):
    """Only the reviewed migration code, tests and documentation may differ."""
    reader = root / 'src/fdisbull/dos_candidate_review.py'
    require(reader.is_file() and reader.resolve() == reader, 'Missing candidate gate')
    pins = re.findall(r"^SOURCES_SHA256 = '([0-9a-f]{64})'$", reader.read_text(), re.M)
    require(len(pins) == 1, 'Missing integration identity')
    data = load(checked(root, 'src/fdisbull/data/dos-default-sources.json', pins[0]))
    assignment = f"SOURCES_SHA256 = '{pins[0]}'".encode('ascii')
    reader_bytes = reader.read_bytes()
    require(reader_bytes.count(assignment) == 1
            and sha(reader_bytes.replace(assignment, b'SOURCES_SHA256')) == data['reader_sha256'],
            'Changed integration reader')
    require((data['source'], data['tree'], data['report']) == (SOURCE, TREE, REPORT_SHA256),
            'Wrong integrated assessment')
    return data


def _source_pin(root, name, expected):
    """Keep historical file checks tied to the actual Git object tested.

    The few files changed to implement this gate must match *both* their
    recorded parent and the reviewed integration. All other inputs are
    still byte-checked directly against the original run.
    """
    try:
        checked(root, name, expected)
    except ValueError:
        index = _integration(root)
        require(name in index['integration'] and index['files'][name][0] == expected,
                'Unreviewed change to ' + name)
        checked(root, name, index['integration'][name])
        require(_original(root, name) == expected, 'Different original source for ' + name)


@cache
def _original(root, name):
    revision = ASSESSMENT if name == 'scripts/verify_qemu_default_requalification.py' else SOURCE
    return sha(subprocess.check_output(['git', '-C', str(root), 'show', revision + ':' + name]))


@cache
def _original_review(root):
    path = 'docs/evidence/qemu-default-25fd7811/verification.json'
    return sha(subprocess.check_output(['git', '-C', str(root), 'show', ASSESSMENT + ':' + path]))


def _source_pins(root, pins):
    for name, value in pins.items():
        require(not Path(name).is_absolute() and '..' not in Path(name).parts, 'Invalid source path')
        _source_pin(root, name, value)


def verify_source(root):
    require(git(root, 'rev-parse', SOURCE + '^{tree}') == TREE, 'Wrong candidate tree')
    changed = git(root, 'diff', '--no-ext-diff', '--no-textconv', '--name-only', SOURCE, '--', '.')
    index = _integration(root)
    delta = index['integration']
    _verify_files(root, delta)
    require(git(root, 'rev-parse', ASSESSMENT + '^') == SOURCE
            and _original_review(root) == REPORT_SHA256, 'Changed original assessment')
    for name in delta:
        old, _ = index['files'][name]
        if old is not None:
            require(old == _original(root, name), 'Incorrect historical file identity for ' + name)
        else:
            require(not git(root, 'ls-tree', SOURCE, '--', name), 'Existing file classified as a new input')
    require(set(changed.splitlines()) <= set(ADDITIONS) | delta.keys(),
            'The checkout differs from the tested implementation')
    untracked = git(root, 'ls-files', '--others', '--exclude-standard', '--',
                    'src', 'packages', 'player', 'native', 'tests', 'patches')
    require(not untracked, 'Unexpected untracked sources')
    for name in (PLAN, LEDGER):
        f = root / name
        require(f.resolve() == f and f.is_file(), 'Missing candidate input')


def xml_nodes(xml_path, *, previous_window=False):
    """Recover ordered pytest node IDs, including parameter ids, from JUnit."""
    out, properties, omitted = [], [], []
    for case in ET.parse(xml_path).iter('testcase'):
        if previous_window and case.find('skipped') is not None:
            omitted.append(case.get('name'))
            continue
        require(all(case.find(k) is None for k in ('failure', 'error', 'skipped')),
                'A selected case failed or skipped')
        name = case.get('name')
        cls = case.get('classname', '')
        f = case.get('file')
        if not f:
            match = re.match(r'^(.+?\.test_[^.]+)(?:\.|$)', cls)
            f = (match[1] if match else cls).replace('.', '/') + '.py'
        require(f and name and not Path(f).is_absolute(), 'Missing relative pytest node')
        suffix = cls.partition(Path(f).stem)[2].strip('.').replace('.', '::')
        out.append('::'.join(filter(None, [f, suffix, name])))
        properties.append([(p.get('name'), p.get('value')) for p in case.iter('property')])
    if previous_window:
        require(omitted == ['test_window_requires_display_on_linux_when_no_driver_is_selected'],
                'Different historical host exclusion')
    require(len(out) == len(set(out)) > 0, 'Empty or repeated test selection')
    return out, properties


def checked(root, name, expected):
    require(valid_hash(expected), 'Missing SHA-256')
    f = root / name
    require(f.is_relative_to(root) and f.resolve() == f and f.is_file(), f'Missing evidence {name}')
    require(sha(f.read_bytes()) == expected, f'Changed evidence {name}')
    return f


# Shared constants and file readers are defined by verify_qemu_default_requalification.
_PRODUCT = {'fdisbull': 'src', 'fdisbull_core': 'packages/fdisbull-core/src', 'fdisbull_player': 'player'}


def _lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def _verify_files(root, pins):
    for name, value in pins.items():
        require(name and not Path(name).is_absolute() and Path(name).as_posix() == name
                and '..' not in Path(name).parts, 'Invalid evidence path')
        checked(root, name, value)


def _modules(root, imports, source):
    out = {}
    for path, value in imports.items():
        normal = path
        if source:
            normal = next((path[len(prefix)+1:] for pkg, prefix in _PRODUCT.items()
                           if path.startswith(prefix + '/' + pkg + '/')), '')
        pkg = normal.partition('/')[0]
        require(pkg in _PRODUCT and normal not in out and normal.endswith('.py'), 'Invalid module origin')
        _source_pin(root, _PRODUCT[pkg] + '/' + normal, value)
        out[normal] = value
    return out


def _counted(d, row, pending, nodes, root):
    ctl = load(checked(d, 'controller.json', row['controller']))
    approval = load(checked(d, 'approval.json', row['approval']))
    require(approval == dict(decision='approve-counted-step-v4', host_commit=SOURCE,
                             pending_sha256=row['manifest'])
            and pending['host_commit'] == ctl['commit'] == SOURCE
            and ctl['pending_sha256'] == row['manifest']
            and row['inputs'] == dict(qemu=pending['qemu_sha256'], firmware=digest(pending['firmware'])),
            'Wrong counted authorization or inputs')
    require(ctl['passed'] is True and ctl['reaped'] == {str(ctl['leader']): 0} and not ctl['signals']
            and not ctl['primary'] and not ctl['secondary'] and ctl['pytest_status']['exitcode'] == 0
            and checked(d, 'exit.log', row['exit']).read_bytes().strip() == b'0'
            and checked(d, 'removed.log', row['removed']).read_bytes().strip(), 'Counted cleanup failed')
    pins = ctl['evidence']
    names = {'events.jsonl', 'junit.xml', 'loaded.json', 'phase.json', 'pytest-status.json', 'pytest.log',
             'case-1/step-json-response.json', 'case-2/step-script-report.json'}
    names.update(f'case-{i}/{name}' for i in range(5) for name in
                 ('boot.log', 'owner.json', 'qemu.log', 'step-dispatches.json', 'step-sequence.json'))
    require(pins.keys() == names and digest(pins) == row['evidence']
            and pins['junit.xml'] == row['junit'] and pins['loaded.json'] == row['imports'],
            'Wrong counted evidence inventory')
    _verify_files(d, pins)
    observed = load(d / 'loaded.json')
    imports = [path for key, path in observed['modules'].items() if key.partition('.')[0] in _PRODUCT]
    require(len(imports) == row['modules'] > 0 and not observed['unapproved'] and not observed['unreadable']
            and all(path.startswith('/source/') for path in imports), 'Counted imports differ')
    paths = {v[8:] for v in observed['modules'].values() if v.startswith('/source/')}
    require(len(paths) == 162 and len(pending['source']) == 8218
            and pending['config']['machine'] == dict(boot_device='floppy', cpu_model='486', cpus=1,
                    firmware='/qemu/pc-bios', memory_mib=32, paused=True, timeout_ms=30000, transport='pipe')
            and len(observed['mapping_hashes']) == 66
            and observed['mapping_hashes'].items() <= pending['python_elf'].items(), 'Counted execution environment')
    for rel in [PLAN, *{n.partition('::')[0] for n in nodes}, *paths]:
        _source_pin(root, rel, pending['source'][rel])
    events = _lines(d / 'events.jsonl')
    require([e['kind'] for e in events] == ['start', 'spawn', 'admit', 'reap', 'published'] * 5
            and [e['node'] for e in events[::5]] == nodes
            and len(set(ctl['owners'])) == len(ctl['owners']) == row['owners'] == 5,
            'Unexpected counted cases or owners')
    for i, (reason, attempts, completed) in enumerate([('step', 3, 3)] * 3
                                                     + [('breakpoint', 2, 1), ('watchpoint', 1, 0)]):
        case = d / f'case-{i}'
        owner = load(case / 'owner.json')
        seq = load(case / 'step-sequence.json')
        require(owner['node'] == nodes[i] and owner['pid'] == ctl['owners'][i]
                and owner['sha256'] == pending['qemu_sha256'] and owner['returncode'] == 0 and not owner['errors']
                and seq['outcome'] == reason and seq['attempted_count'] == len(load(case / 'step-dispatches.json')) == attempts
                and seq['completed_count'] == completed and seq['complete'] is (completed == 3),
                'Counted stop or ownership mismatch')
        stops = seq['steps'] + ([] if seq['complete'] else [seq['terminal_stop']])
        require([e['session']['stop_reason']['address'] for e in stops] == ['0x7c32', '0x7c33', '0x7c2e'][:attempts]
                and seq['requested_count'] == 3 and not seq['timed_out'] and seq['instruction_completed'] is None
                and owner['mapping_hashes'] == pending['qemu_elf']
                and set(owner['logs']) == {'boot.log', 'qemu.log'}
                and all(item['sha256'] == pins[f'case-{i}/{k}'] for k, item in owner['logs'].items()),
                'Unverified counted stop prefix or producer')
        if i < 3:
            require([v['registers']['registers']['rip'] for v in seq['steps']] == ['0x32', '0x33', '0x2e'],
                    'Unexpected counted step locations')


def _guarded(d, row, pending, nodes, root, label, argv):
    name = d.name
    decision = load(checked(d.parents[1], f'scene02-{name}-decision.json', row['decision']))
    start = load(checked(d, 'started.lock', row['started']))
    verify = load(checked(d, 'verification.json', row['verification']))
    obs = load(checked(d, 'observations.json', row['evidence']))
    ctl = load(checked(d, 'ownership.json', row['controller']))
    require(decision == dict(decision='accepted', profile=name, source_commit=SOURCE, input_sha256=row['manifest'])
            and start['decision_sha256'] == row['decision']
            and start['input_sha256'] == obs['inputs_sha256'] == row['manifest']
            and pending['commit'] == start['commit'] == obs['commit'] == SOURCE and pending['tree'] == TREE
            and pending['profile'] == start['profile'] == obs['profile'] == verify['profile'] == name
            and pending['selector'] == label and pending['argv'] == argv
            and row['inputs'] == {k: v['sha256'] for k, v in pending['inputs'].items()},
            'Guarded authorization or selection mismatch')
    require(verify['pass_observed'] is True and verify['observations_sha256'] == row['evidence']
            and obs['postflight'] is True and ctl.items() <= obs.items()
            and ctl['normal_exit'] and ctl['group_gone'] and ctl['leader_reaped'] and ctl['worker_exit'] == 0,
            'Incomplete guarded verification or cleanup')
    owners = row['owners']
    cases = pending['cases']
    require([x['node'] for x in cases] == nodes and len(obs['cases']) == len(nodes)
            and obs['cases'].keys() == obs['case_ms'].keys() == {x['name'] for x in cases}
            and all(obs['cases'][x['name']]['passed'] is True
                    and obs['cases'][x['name']]['owners'] == x['owners'] for x in cases)
            and sum(x['owners'] for x in cases) == obs['owner_count'] == owners,
            'Incomplete guarded cases or owners')
    limits = obs['deadline_s']
    require(limits == pending['limits'] and all(0 < t < limits['case_s'] * 1000 for t in obs['case_ms'].values())
            and sum(obs['case_ms'].values()) <= ctl['worker_ms'] < limits['cases_s'] * 1000
            and ctl['worker_ms'] < verify['elapsed'] * 1000 < limits['whole_s'] * 1000, 'Guarded deadline exceeded')
    pins = obs['evidence']
    names = {'worker.log', 'observer.json', 'origins.json', 'ownership.json', 'report.xml'}
    names.update(f'owner-{i}-{kind}.log' for i in range(owners) for kind in ('boot', 'qemu'))
    require(pins.keys() == names and pins['origins.json'] == row['imports']
            and pins['ownership.json'] == row['controller'] and pins['report.xml'] == row['junit'],
            'Wrong guarded evidence inventory')
    _verify_files(d, pins)
    origins = load(d / 'origins.json')
    modules = {v[1]: v[2] for v in origins.values() if v[0] == 'staged'}
    require(len(modules) == row['modules'] > 0 and all(v[0] == 'staged' for k, v in origins.items()
            if k.partition('.')[0] in _PRODUCT), 'Wrong guarded module origin')
    _modules(root, modules, False)
    for rel in [PLAN, *{n.partition('::')[0] for n in nodes}]:
        _source_pin(root, rel, pending['source'][rel])
    _source_pins(root, {v[1]: v[2] for v in origins.values() if v[0] == 'source'})


def _raw_probe(d, row, nodes, fields, meta, spawns, root):
    require(len(set(e['child'] for e in spawns)) == len(spawns), 'Repeated probe owner')
    if row['id'] == 'raster-proof-host-direct-wheel03':
        probe = load(checked(d, 'source-probe.log', row['c_probe_readback']))
        manifest = load(root / 'native/qemu-raster-proof/source-manifest.json')
        header, = [f for f in manifest['files'] if f['path'] == 'hw/display/fdisbull-raster.h']
        require(probe['compiled'] is True and probe['wrapper_accepted'] is False
                and probe['program_exits'] == len(nodes) == 9 and probe['nodes'] == nodes
                and probe['junit'] == row['junit'] and probe['witness'] == row['evidence']
                and probe['controller'] == meta['controller'] and probe['test'] == meta['tests'][nodes[0].split('::')[0]]
                and probe['patch'] == manifest['patch_sha256']
                and probe['inputs']['fdisbull-raster.h'] == header['patched_sha256']
                and len(spawns) == 10 and all(e['role'] == 'tool' for e in spawns)
                and Path(spawns[0]['path']).name == 'cc' and len({e['path'] for e in spawns[1:]}) == 1
                and Path(spawns[1]['path']).name == 'probe', 'Missing compiled probe evidence')
        return
    review = row['device_review']
    require(nodes == ['tests/test_qemu_ide_pio_native.py::test_ide_pio_read']
            and len(fields[0]) == len(dict(fields[0])) == 8 and digest(review) == row['device_readback']
            and review['role'] == 'raw_device_no_application_import' and review['original_wrapper_pass'] is False
            and [e['role'] for e in spawns] == ['tool', 'qemu', 'qemu'] and Path(spawns[0]['path']).name == 'nasm',
            'Missing raw device observations')
    observed = dict(fields[0])
    require(observed['disk_sha256'] == review['disk'] and observed['producer_sha256'] == review['producer']
            == row['inputs']['FDISBULL_QEMU_DOS'], 'Wrong raw device or disk')
    pattern = [(0, 2), 80, (2, 3), (1, 4), (0, 5), 80, 80, (1, 7), (0, 8), 80, 65, 4,
               (0, 9), 80, (0, 10), 88, 80, 1, (0, 11), 80]
    for key, child in zip(('default', 'sync'), spawns[1:], strict=True):
        require(child['sha256'] == review['producer'] and child['child'] == int(observed[key + '_pid']),
                'Wrong device owner')
        data = bytes.fromhex(observed[key + '_report'])
        polls = []
        for item in pattern:
            if isinstance(item, int):
                require(data[:1] == bytes([item]), 'Wrong device status')
                data = data[1:]
            else:
                count = int.from_bytes(data[2:6], 'little')
                require(len(data) >= 8 and data[1] == 88 and tuple(data[6:8]) == item
                        and ((data[0] == 88 and not count) or (data[0] & 128 and count)), 'Wrong device transfer')
                polls.append(count)
                data = data[8:]
        require(not data and polls == json.loads(observed[key + '_retries']) == review['polls'][key]
                and any(polls) == (key == 'default'), 'Wrong device retries')


def _isolated_dice(nodes, fields, imports, spawns, proc, leader, root):
    """One test starts two supervised Python workers with a minimal environment.

    Both runs bind the recorded group starts and cleanup assertions.
    The separate PATH check also retains the full owner receipts.
    """
    case = 'tests/test_qemu_dice_idle_process_native.py::test_five_dice_idle_reopens_in_fresh_json_server'
    require(len(nodes) == 17 and nodes.count(case) == 1, 'Missing original-games transfer')
    properties = dict(fields[nodes.index(case)])
    previous = load(root / LEDGER)['surface_reviews']['scene-workflows']['observations']['independent']
    require(len(previous['transfer']) == 6 and previous['transfer'].items() <= properties.items(),
            'Changed Five Dice transfer observations')
    hashes = [properties[k + '_owner_sha256'] for k in ('producer', 'receiver')]
    require(all(map(valid_hash, hashes)) and hashes[0] != hashes[1]
            and properties['restored_score'] == '37' and properties['transfer_runs_ended'] == '2'
            and properties['transfer_sessions'] == '3' and properties['game_exit_code'] == '0'
            and properties['retained_json_replies'] == "['capabilities', 'debug-launch', 'debug-status']"
            and sum(int(dict(x)['qemu_game_machines_reaped']) for x in fields) == 39,
            'Wrong selected game ownership or JSON transfer')
    required = {'fdisbull/cli.py', 'fdisbull/debugger.py', 'fdisbull/qemu_dos_process.py',
                'fdisbull/qemu_dos_checkpoint.py', 'fdisbull_core/pipe_rpc.py'}
    workers = [e for e in spawns if e['role'] == 'python']
    require(required <= imports.keys() and len(workers) == 2
            and all(e['pid'] == leader and e['child'] == e['group'] != leader and e['appended'] is False
                    for e in workers)
            and set(proc['unobserved']) == {e['child'] for e in workers} and len(proc['unobserved']) == 2,
            'Unexpected Five Dice process topology')


def _dice_receipts(d, w, fields, spawns, meta):
    """Bind the second run's saved worker reports to the two independent group leaders."""
    columns, = [dict(row) for row in fields if 'restored_score' in dict(row)]
    workers = [e['child'] for e in spawns if e['role'] == 'python']
    tools = [e['path'] for e in spawns if e['role'] == 'tool']
    require(tools.count('/bin/ps') == 2 and any(Path(p).name == 'mtools' for p in tools)
            and all(p == '/bin/ps' or Path(p).name == 'mtools' for p in tools), 'Unrecognized game helper')
    for role, pid in zip(('producer', 'receiver'), workers, strict=True):
        key, = [k for k in w['reports'] if Path(k).name == role + '-owner.json']
        expected = columns[role + '_owner_sha256']
        require(w['reports'][key] == expected and '..' not in Path(key).parts, 'Wrong game worker digest')
        owner = load(checked(d / 'reports', key, expected))
        args = owner['command']
        require(owner['format'] == 'fdisbull-owned-cold-process-recovery-1'
                and owner['state'] == 'finished' and owner['passed'] and owner['returncode'] == 0
                and owner['timeout_seconds'] == 120 and not owner['timed_out'] and not owner['interrupted']
                and owner['observed_exit_status'] == 0 and owner['signals'] == ['KILL']
                and owner['group_signals'] == [{'signal': 'KILL', 'outcome': 'only-exited-leader'}]
                and not owner['cleanup_error'] and owner['group_gone'] and owner['leader_reaped']
                and owner['pid'] == owner['pgid'] == pid and args[:3] == [meta['cmd'][0], '-B', '-P']
                and len(args) == 6 and Path(args[3]).name == 'test_qemu_dice_idle_process_native.py'
                and args[4] == role and valid_hash(args[5]), f'Wrong {role} cleanup')


def _cold_workers(d, row, w, leader):
    require(row['id'] in {'checkpoint-snake-rpc-paired-stable-01', 'checkpoint-snake-rpc-paired-layers-01'}
            and len(w['reports']) == 2 and set(row['paired_owners']) == {'dosbox', 'qemu'},
            'Wrong cold receiver pair')
    workers = set()
    meta = load(d / 'inputs.json')
    executable = Path(meta['cmd'][0])
    profile = Path(meta['environment']['QDU_STAGE']).parents[2]
    script = profile / 'checkout/tests/test_paired_snake_checkpoint_rpc_native.py'
    for engine in ('dosbox', 'qemu'):
        key, = [key for key in w['reports'] if Path(key).name == engine + '-owner.json']
        receipt = load(checked(d / 'reports', key, w['reports'][key]))
        pid = receipt['pid']
        event = _lines(d / f'process-{pid}.jsonl')[0]
        require(receipt['format'] == 'fdisbull-owned-cold-process-recovery-1'
                and receipt['state'] == 'finished' and receipt['pid'] == receipt['pgid'] == event['sid']
                == event['group'] == event['pid'] and event['parent'] == leader and pid not in workers
                and receipt['command'] == [str(executable), '-B', str(script), engine]
                and Path(event['executable']) == executable.with_name('python3.13')
                and receipt['timeout_seconds'] == 150
                and receipt['cleanup_grace_seconds'] == 2 and receipt['timed_out'] is False
                and receipt['interrupted'] is receipt['cleanup_error'] is None
                and receipt['passed'] is receipt['group_gone'] is receipt['leader_reaped'] is True
                and receipt['signals'] == ['KILL']
                and receipt['group_signals'] == [dict(signal='KILL', outcome='only-exited-leader')]
                and receipt['returncode'] == receipt['observed_exit_status'] == 0
                and row['paired_owners'][engine] == {k: receipt[k] for k in (
                    'passed', 'leader_reaped', 'group_gone', 'cleanup_error', 'timeout_seconds')},
                'Unverified cold receiver')
        workers.add(pid)
    return workers


def _window_helpers(d, row, w, root, leader):
    """The window tests write short stand-ins that the RPC owner closes on purpose."""
    import ast
    from collections import Counter

    meta = load(checked(d, 'inputs.json', row['manifest']))
    kit = meta['test_kit']
    source = 'tests/test_dosbox_window.py'
    require(kit.keys() == {'pyproject.toml', 'tests/conftest.py', 'tests/test_dos_loader.py', source,
                           'tests/test_dosbox_window_native_contract.py', 'experimental/dosbox-x/headless-agent.patch',
                           'experimental/dosbox-x/layers/headless-agent.patch'}
            and row['test_kit'] == digest(kit), 'Changed window test inputs')
    _verify_files(root, kit)
    # Recover the five authored helper bodies without executing test code.
    tree = ast.parse((root / source).read_bytes())
    writes = sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute) and n.func.attr == 'write_text'), key=lambda n: n.lineno)
    names = ['agent', 'early-close', 'persistent-agent', 'persistent-agent', 'early-exit-backend']
    expected = {}
    for name, write in zip(names, writes, strict=True):
        arg, = write.args
        if isinstance(arg, ast.JoinedStr):
            prefix, caller, body = arg.values
            require(prefix.value == '#!' and ast.unparse(caller.value) == 'sys.executable',
                    'Unexpected test helper interpreter')
            data = '#!' + meta['cmd'][0] + body.value
        else:
            data = ast.literal_eval(arg)
        pin = sha(data.encode())
        require(expected.setdefault(name, pin) == pin, 'Mismatched persistent helper')
    launched = w['fixture_processes']
    counts = Counter(p['file'] for p in launched.values())
    require(counts == {'agent': 13, 'persistent-agent': 2, 'early-close': 1, 'early-exit-backend': 1}
            and all(p['sha256'] == expected[p['file']] for p in launched.values()), 'Wrong window helper set')
    leader_events = _lines(d / f'process-{leader}.jsonl')
    child, = [e['child'] for e in leader_events if e.get('role') == 'python']
    nested = _lines(d / f'process-{child}.jsonl')
    require(nested[0]['parent'] == leader and len(nested) == 3 and Path(nested[1]['path']).name == 'persistent-agent'
            and set(nested[-1]['imports']) == {
                'fdisbull/__init__.py', 'fdisbull/debug_errors.py', 'fdisbull/dos_launch_profile.py',
                'fdisbull/dosbox_rpc.py', 'fdisbull_core/__init__.py', 'fdisbull_core/pipe_rpc.py'
            }, 'Incorrect interpreter for cycle cleanup')
    seen = {str(e['child']): (e['pid'], Path(e['path']).name) for e in leader_events + nested
            if e.get('role') == 'tool' and Path(e['path']).name in expected}
    require(seen == {k: (v['parent'], v['file']) for k, v in launched.items()}, 'Unaccounted helper launch')
    return {int(pid): v for pid, v in launched.items()}


def _processes(d, row, w, root, leader, imports, source):
    from collections import Counter

    workers = _cold_workers(d, row, w, leader) if 'paired_owners' in row else set()
    fixtures = _window_helpers(d, row, w, root, leader) if row['id'] == 'window-legacy-layers-02' else {}
    reviewed = row.get('child_scope')
    if reviewed:
        require(valid_hash(reviewed['evidence']) and row['id'] in {
            'workflow-legacy-layers-03', 'inventory-and-public-host-direct-wheel01',
            'consumer-delivery-host-direct-wheel02', 'fallback-host-direct-wheel02',
            'guest-doctor-host-direct-01', 'offline-client-host-direct-01', 'offline-client-native-direct-01',
            'renderer-frame-legacy-stable-02', 'vendor-observation-host-direct-wheel02',
            'consumer-qemu-native-direct-01'}, 'Unrecognized child evidence')
    files = {n for n in w['files'] if re.fullmatch(r'process-[0-9]+\.jsonl', n)}
    require(f'process-{leader}.jsonl' in files and files == {p.name for p in d.glob('process-*.jsonl')},
            'Wrong process file inventory')
    spawns, finished, loaded = [], 0, dict(imports)
    for name in sorted(files):
        events = _lines(d / name)
        require(events and events[0]['event'] == 'start', 'Missing interpreter start')
        pid = events[0]['pid']
        require(name == f'process-{pid}.jsonl' and all(e['pid'] == pid for e in events)
                and (events[0]['group'] == (pid if pid in workers else leader)
                     or (reviewed and pid != leader)), 'Wrong interpreter identity')
        if pid in fixtures:
            helper = fixtures[pid]
            require(events[0]['parent'] == helper['parent'] and events[0]['group'] == leader,
                    'Wrong window helper process')
            if helper['file'] != 'early-exit-backend':
                require(len(events) == 1, 'Changed interrupted helper')
                continue
            require(len(events) == 2 and not events[-1]['imports'], 'Wrong early exit')
        if events[-1]['event'] != 'finish':
            # These separately reviewed exec/peer records only contain a start event.
            require(reviewed and pid != leader and len(events) == 1, 'Unfinished interpreter')
            continue
        finished += 1
        require(not events[-1]['unexpected'], 'Unexpected interpreter imports')
        modules = _modules(root, events[-1]['imports'], source)
        if pid == leader:
            require(imports.items() <= modules.items(), 'Leader import mismatch')
        loaded.update(modules)
        for e in events[1:-1]:
            isolated = row['id'] in DICE_RUNS and e.get('role') == 'python'
            group = e['child'] if e.get('child') in workers or isolated else pid if pid in workers else leader
            require(e['event'] == 'spawn' and (e['group'] in (None, group) or reviewed), 'Bad child event')
            spawns.append(e)
    proc = w['processes']
    counts = dict(Counter(e['role'] for e in spawns))
    require(not proc['import_drift'] and counts == row['children'] and digest(loaded) == row['imports_with_children'],
            'Changed interpreter closure or child launches')
    if not reviewed:
        children = [e['child'] for e in spawns if e['role'] == 'python']
        if workers:
            require(len(children) == 2 and set(children) == workers, 'Missing receiver process')
        direct = len(children)
        if row['id'] in DICE_RUNS:
            require(direct == 2 and len(files) == 1, 'Unexpected independent game workers')
            children = []
        if row['id'] == 'appkit-window-native-direct-01':
            # Three -I -B -c probes intentionally ignore sitecustomize. They
            # test truncated renderer output, timeout and cancellation.
            require(direct == 3 and len(files) == 1 and children == proc['unobserved']
                    and all(e['role'] == 'python' and e['group'] == leader and not e['appended']
                            for e in spawns[:3]) and len(set(children)) == 3, 'Unexpected isolated renderer probes')
            children = []
        if fixtures:
            require(direct == 1 and proc['completed'] == 3 and counts == {'reference': 1, 'python': 1, 'tool': 21},
                    'Wrong fallback interpreter or helper count')
            children += list(fixtures)
        if row['id'] == 'runtime-scene-act-host-layers-wheel03':
            # test_output_cli forces the checkout's src or player path.
            # Four CLI calls, two usage errors, one server and two three-call exports.
            require(direct == len(set(children)) == 13 and all(
                e['pid'] == leader and e['group'] == leader for e in spawns if e['role'] == 'python')
                and set(children) == set(proc['unobserved']) and row['tests'] == 1130,
                'Changed CLI subprocess coverage')
            children = []
        if row['id'] in ('core-native-direct-proof02', 'runtime-scene-act-host-layers-wheel03'):
            # These four launches are the scripts created by test_qemu_machine.
            # The start/close stand-in is intentionally terminated by the test.
            helpers = [e for e in spawns if Path(e['path']).name == 'identity-qemu']
            require(not children and len(helpers) == 4 and all(
                e['role'] == 'tool' and e['pid'] == leader and e['group'] == leader for e in helpers)
                and len({e['child'] for e in helpers}) == 4 and helpers[0]['path'] == helpers[1]['path']
                and len(set(e['path'] for e in helpers)) == 3, 'Unexpected machine identity commands')
            children = [helpers[i]['child'] for i in (0, 2, 3)]
            for child in children:
                events = _lines(d / f'process-{child}.jsonl')
                require(len(events) == 2 and events[0]['parent'] == leader and not events[-1]['imports'],
                        'Unexpected helper import or descendant')
        if row['id'] == 'consumers-host-layers-wheel04':
            # The capability and no-dependencies doctor tests use Python -S.
            require(direct == len(set(children)) == 3 and proc['unobserved'] == [children[0], children[2]]
                    and row['tests'] == 1069 and counts['qemu'] == 2 and counts['reference'] == 6,
                    'Missing isolated consumption checks')
            children = children[1:2]
            player = _lines(d / f'process-{children[0]}.jsonl')
            require(len(player) == 2 and player[0]['parent'] == leader and set(player[-1]['imports']) == {
                'fdisbull_player/' + x + '.py' for x in ('__init__', 'batch', 'live', 'player', 'runtime')
            }, 'Wrong cold Player')
        if row['id'] == 'macro-native-stable-proof02':
            require(counts == {'qemu': 4, 'tool': 12} and row['tests'] == 2
                    and 'FDISBULL_DOSBOX' in row['inputs'] and len(w['reports']) == 3,
                    'Native macro scope changed')
        require((not proc['unobserved'] or row['id'] in (
                    'runtime-scene-act-host-layers-wheel03', 'consumers-host-layers-wheel04',
                    'appkit-window-native-direct-01', *DICE_RUNS))
                and proc['completed'] == finished and counts == proc['counts']
                and len(children) + 1 == len(files) and {f'process-{n}.jsonl' for n in [leader, *children]} == files,
                'Missing interpreter evidence')
    return spawns


def _campaign_helpers(row, label, spawns):
    """Recorded assembly and disk staging use the declared host tools."""
    expected = {'mtools': 'FDISBULL_QEMU_DOS_MCOPY', 'nasm': 'NASM'}
    observed = {}
    for event in spawns:
        if event['role'] != 'tool':
            continue
        name = Path(event['path']).name
        require(name in expected and expected[name] in row['inputs'], 'Unexpected native helper')
        info = observed.setdefault(name, dict(option=expected[name], observed_path=digest(event['path']), count=0))
        require(info['observed_path'] == digest(event['path']), 'Changed tool location')
        info['count'] += 1
    require(observed == row.get('checked_tools', {}) and row['children']['qemu'] > 0
            and set(row['children']) <= {'qemu', 'qemu_img', 'python', 'tool'},
            f'Unbound native helper for {label}')


def _tone_capture(d, row, meta, spawns):
    """The tone cases invoke the layers executable through their own capture command."""
    import shlex

    req = meta['requirements']
    target = req.get('FDISBULL_DOSBOX_GAME_PARITY') or req['FDISBULL_DOSBOX']
    command = '#!/bin/sh\nexec ' + shlex.quote(target) + ' "$@" -c "ALIAS CAPW=DX-CAPTURE /A /-D"\n'
    expected = sha(command.encode())
    data = load(checked(d, 'supplement.log', row['supplement']))['observations']
    alias = data['alias']
    owners = [e for e in spawns if e['role'] == 'reference']
    require(alias['alias'] == expected and alias['image'] == meta['inputs'][target]
            == row['inputs']['FDISBULL_DOSBOX'] == row['inputs']['FDISBULL_DOSBOX_GAME_PARITY']
            and len(owners) == alias['owners'] == alias['roles']['layers_via_wave_alias'] == 3
            and all(Path(e['path']).name == 'dosbox-capture-wave' and e['sha256'] == expected for e in owners)
            and alias['roles']['qemu'] > 0 and row['capture_wrapper'] == expected, 'Wrong audio wrapper')
    require(set(data['cases']) == {'S-legacy-default', 'O-legacy-default', 'S-s16-stereo'}
            and data['cases']['S-legacy-default']['stereo_loss'] is True
            and data['cases']['S-s16-stereo']['stereo_loss'] is False, 'Missing audio capture comparison')
    return expected


def _ordinary(d, row, label, mode, root, plan, nodes, fields):
    from collections import Counter

    meta = load(checked(d, 'inputs.json', row['manifest']))
    w = load(checked(d, 'witness.json', row['evidence']))
    pins = w['files']
    require({'events.jsonl', 'pytest.log', 'inputs.json', 'results.xml', 'start.json', 'end.json'} <= pins.keys()
            and pins['inputs.json'] == row['manifest'] and pins['results.xml'] == row['junit']
            and pins['end.json'] == row['processes'], 'Incomplete witness inventory')
    _verify_files(d, pins)
    source = mode.endswith('/source')
    require(meta['plan'] == label and meta['profile'] == mode.partition('/')[0]
            and meta['source'] == SOURCE and meta['tree'] == TREE
            and meta.get('origin', 'staged') == row['origin'] == ('source' if source else 'staged')
            and meta['controller'] == row['controller'] and meta['hook'] == row['observer']
            and meta.get('observer') == row.get('observer_code') and meta['artifacts'] == row['artifacts'],
            'Profile or producer identity differs')
    if 'origin' in meta:
        base = meta['environment']['QDU_STAGE'].rstrip('/')
        paths = {pkg: base + ('/' + prefix if source else '') + '/' + pkg + '/__init__.py'
                 for pkg, prefix in _PRODUCT.items()}
        require(pins['roots.json'] == row['root_check'] and load(d / 'roots.json') == paths,
                'Wrong distribution root')
    if label in ('checkpoint-tsr-paired', 'checkpoint-alias-paired') and mode == 'layers':
        require(pins['shutdowns.log'] == row['shutdowns'], 'Unbound shutdowns')
        view = load(d / 'shutdowns.log')
        require(view['controller'] == meta['shutdown_reader'], 'Wrong cleanup observer')
        verify_shutdowns(view, row['manifest'], row['junit'], row['processes'], failed=False,
                         aliases=label == 'checkpoint-alias-paired')
    if label == 'v86-manager-recovery-native':
        require('manager-streams.jsonl' in pins and meta['supplement'] == {
            'requal/manager_streams.py': 'df456c0419c33bd5a43eb21dd798b37f3ef97b662d6b58859e435a9e04057183'
        }, 'Missing V86 stream observer')
    if label in ('consumers-host', 'workflow-legacy'):
        require(meta['environment']['PYTHONSAFEPATH'] == '1' and 'fdisbull_player' in meta['cmd'],
                'Player was not preloaded from the staged distribution')
    spec = plan['test_sets'][label]
    def requirements(key):
        profile = plan['environment_profiles'][key]
        values = {}
        for parent in profile.get('extends', []):
            values.update(requirements(parent))
        values.update(dict.fromkeys(profile.get('inputs', [])))
        values.update(profile.get('require', {}))
        return values

    req = meta['requirements']
    require(digest(req) == row['settings'] and all(req.get(k) and (v is None or v == req[k]) and meta['environment'].get(k) == req[k]
                for k, v in requirements(spec['environment_profile']).items())
            and row['inputs'] == {k: meta['inputs'][v] for k, v in req.items()
                                  if isinstance(v, str) and v.startswith('/')}, 'Wrong profile requirements')
    cmd = meta['cmd']
    pos, = [i for i, arg in enumerate(cmd) if arg.startswith('--junitxml=')]
    extra = [arg for arg in cmd[5:pos] if arg.startswith(('--deselect', '--ignore', '-k', '-m', '--collect'))]
    # The Linux-only refusal runs in the independent ARM64 receipt.
    split = ['--deselect=tests/test_dosbox_window.py::test_window_requires_display_on_linux_when_no_driver_is_selected']
    expected = split if label == 'window-legacy' else []
    if expected:
        require(len(nodes) == 51 and split[0].partition('=')[2] not in nodes, 'Wrong macOS window selection')
    require(cmd[1:5] == ['-B', '-m', 'pytest', '-q'] and cmd[pos+1:] == spec['argv'][4:] and extra == expected,
            'Unexpected selection or exclusions')
    targets = [v for v in spec['argv'][4:] if not v.startswith('-') and '.py' in v]
    require(digest(meta['tests']) == row['sources']
            and meta['tests'].keys() == {PLAN, 'tests/conftest.py', *(t.partition('::')[0] for t in targets)}
            and all(any(n == t or n.startswith((t + '::', t + '[')) for n in nodes) for t in targets)
            and all(any(n == t or n.startswith((t + '::', t + '[')) for t in targets) for n in nodes),
            'Wrong selected tests')
    _source_pins(root, meta['tests'])
    start, end = load(d / 'start.json'), load(d / 'end.json')
    require(end['leader'] == start['leader'] == start['group'] == end['group']
            and end['leader_reaped'] and end['group_gone'] and not end['signals']
            and end['returncode'] == w['returncode'] == 0 and w['pins'] and w['matching']
            and w['cases'] == len(nodes) and w['error'] == w['failure'] == w['skipped'] == 0, 'Bad run or cleanup')
    ev = _lines(d / 'events.jsonl')
    collected, = [e['nodes'] for e in ev if 'nodes' in e]
    subs = Counter(e['subtest'] for e in ev if 'subtest' in e)
    require(collected == nodes == [e['node'] for e in ev if e.get('phase') == 'call']
            and all(e.get('result', 'passed') == 'passed' and 'invalid_origin' not in e for e in ev)
            and ev[-1]['status'] == 0 and subs == w.get('subtests', {}) and subs.keys() <= set(nodes)
            and sum(subs.values()) == row.get('subtests', 0), 'Event sequence differs')
    imports = ev[-1]['imported']
    require(digest(imports) == row['imports'] and len(imports) == w['modules'] == row['modules'],
            'Wrong loaded modules')
    normal = _modules(root, imports, source)
    require(digest(normal) == row['normalized_imports'], 'Wrong normalized module closure')
    spawns = _processes(d, row, w, root, end['leader'], normal, source)
    if label == 'audio-native' or (label.startswith('doom-') and label != 'doom-inputs-host'):
        _campaign_helpers(row, label, spawns)
    if label == 'appkit-window-native':
        renderer = 'tests/test_qemu_native_window.py::test_truncated_or_unresponsive_renderer_cannot_hold_owner'
        require([s for s in nodes if s.startswith(renderer)] == [f'{renderer}[{x}]' for x in ('eof', 'timeout', 'cancel')],
                'Missing unresponsive renderer cases')
    if label == 'real-game-qemu-only':
        require(row['id'] in DICE_RUNS, 'Wrong independent profile')
        _isolated_dice(nodes, fields, imports, spawns, w['processes'], end['leader'], root)
        if row['id'] == DICE_RUNS[1]:
            _dice_receipts(d, w, fields, spawns, meta)
    capture = _tone_capture(d, row, meta, spawns) if label == 'audio-paired' else None
    for event in spawns:
        if event['role'] == 'reference' and capture is not None:
            require(event['sha256'] == capture, 'Unbound reference command')
        elif event['role'] in ('qemu', 'qemu_img', 'reference'):
            require(event['sha256'] in row['inputs'].values(), 'Unbound emulator or image tool')
    if row['id'] in ('sync-pio-native-direct-01', 'raster-proof-host-direct-wheel03'):
        require(w['pass'] is False and not imports, 'Wrong raw probe wrapper')
        _raw_probe(d, row, nodes, fields, meta, spawns, root)
    else:
        require(w['pass'] is True and (imports or (row['id'] == 'offline-client-native-direct-01'
                and row.get('child_scope') and valid_hash(w['offline_bundle']))), 'Unverified test run')
    if label in {'desqview-native', 'desqview-game-native', 'desqview-dice-native', 'fallback-paired',
                 'audio-native', 'audio-paired', 'appkit-window-native', 'retained-preview-native'} or 'supplement' in row:
        checked(d, 'supplement.log', row['supplement'])
    reports = w.get('reports', {})
    expected = {'doom-qemu-only', 'protected-doom-code-native', 'checkpoint-input-paired',
                'checkpoint-snake-rpc-paired', 'protected-paged-le-code-paired',
                'protected-remap-tracking-paired', 'real-game-paired', 'doom-fresh-process-checkpoint-native',
                'doom-leveltime-checkpoint-native', 'doom-sync-pio-native', 'doom-qemu-pistol-guest-exit-native'}
    if reports or 'measurements' in row or label in expected:
        require(reports and digest(reports) == row['measurements'], 'Wrong report inventory')
        _verify_files(d / 'reports', reports)


def read_run(logs, record, label, mode, source_root):
    tag = record['id']
    require(tag in GUARDED or re.fullmatch('[a-z0-9-]+', tag), 'Unknown run id')
    d = logs / tag
    plan = load(source_root / PLAN)
    xml = 'junit.xml' if tag == 'counted-live' else 'report.xml' if tag in GUARDED else 'results.xml'
    nodes, fields = xml_nodes(checked(d, xml, record['junit']))
    require(len(nodes) == record['tests'] and digest(nodes) == record['nodes']
            and digest(fields) == record['properties'] and sum(map(len, fields)) == record['recorded_properties'],
            'Wrong observed nodes or properties')
    if tag in GUARDED:
        pending = load(checked(d, 'pending.json', record['manifest']))
        require(mode == 'direct' and (len(nodes), record['owners']) == GUARDED[tag], 'Unexpected owner profile')
        if tag == 'counted-live':
            require(label == 'counted-step-owned' and record['origin'] == 'linux-arm64-export',
                    'Wrong counted selection')
            _counted(d, record, pending, nodes, source_root)
        else:
            require(record['origin'] == 'staged', 'Wrong guarded origin')
            _guarded(d, record, pending, nodes, source_root, label, plan['test_sets'][label]['argv'])
    else:
        _ordinary(d, record, label, mode, source_root, plan, nodes, fields)
    return nodes


def selected(operation, label, name, nodes):
    hits = [n for n in nodes if n == name or n.startswith(name + '[')]
    if label == 'checkpoint-script-native' and operation in ANCHOR:
        hits = [n for n in hits if n == name + '[' + ANCHOR[operation] + ']']
    if label == 'coordinate-client-paired':
        hits = [n for n in hits if n.endswith('-' + operation + ']')]
        require(len(hits) == 3, 'Missing coordinate route or interrupted input')
    require(hits, f'Missing observation for {operation} in {label}')
    return set(hits)


def verify_anchors(inputs, rows, suites):
    """Check each actual case against the operation and the requested process role."""
    for name, contract in rows.items():
        covered = {}
        for label, functions in contract['direct'].items():
            require(functions and len(set(functions)) == len(functions), f'Empty test mapping for {name}')
            for record in inputs[label].values():
                tag = record['id']
                observed = suites[tag]
                matched = set()
                for function in functions:
                    matched |= selected(name, label, function, observed)
                ordered = [n for n in observed if n in matched]
                covered[tag] = [len(ordered), digest(ordered)]
        require(digest(covered) == contract['bindings'] and len(covered) == contract['observed_variants']
                and sum(count for count, _ in covered.values()) == contract['asserted_cases'],
                f'Case bindings changed for {name}')


def verify_shutdowns(proof, inputs, results, end, *, failed, aliases=False):
    expected = ('9ea62af9a667cec2c77a1df53d01374908fe864568c599e071d86c971dab4a53' if aliases else
                'ca7bbb01ceada4e92da717d37dd4d22fb63c05a9688894ff9df7a51bcb673135')
    require(proof['controller'] == expected
            and (proof['inputs'], proof['junit'], proof['process']) == (inputs, results, end),
            'Resident program observation belongs to a different run')
    labels = ['test_paired_nested_tsr_' + name + str(i) for name in ('cold_re', 'handler') for i in range(2)]
    if aliases:
        labels = ['client']
        require(proof['loads'] == 2 and proof['runs'] == (3 if failed else 4), 'Wrong alias run history')
    elif failed:
        labels.pop()
    pairs = proof['shutdowns']
    require(pairs.keys() == set(labels) and all(len(q) == 2 for q in pairs.values()),
            'Missing original or recovered shutdown')
    require(len({v['event_sha256'] for q in pairs.values() for v in q}) == 2 * len(labels),
            'Duplicated shutdown evidence')
    for name in labels:
        for i, event in enumerate(pairs[name]):
            interrupted = failed and name == labels[-1] and i == 1
            require(valid_hash(event['event_sha256']) and event['exit'] == (37 if aliases else 17)
                    and event['code'] == 0 and event['reaped'] is True
                    and event['status'] == ('interrupted' if interrupted else 'closed')
                    and event['cleanup_marker'] is interrupted, 'Resident cleanup state changed')


def verify_history(report, logs):
    earlier = report['earlier']
    required = {'guarded-01/checkpoint', 'public-call-paired-layers-proof02', 'core-legacy-layers-01',
                'windows-win16-direct-01', 'workflow-legacy-layers-02', 'consumer-console-01',
                'guarded-edits-and-source-host-direct-wheel01', 'raster-proof-host-direct-wheel03',
                'sync-pio-native-direct-01', 'protected-remap-tracking-paired-pse-01', 'execution',
                'v86-manager-recovery-native-direct-01', 'v86-manager-recovery-native-direct-src01',
                'consumers-host-layers-wheel03', 'checkpoint-tsr-paired-layers-01',
                'checkpoint-alias-paired-layers-01', 'counted-live', 'count-preflight-unmounted-01',
                'doom-mouse-button-native-direct-01', 'doom-qemu-only-direct-01',
                'doom-existing-saves-native-direct-01', 'doom-fresh-process-checkpoint-native-direct-01',
                'window-legacy-layers-01'}
    require(required <= earlier.keys(), 'Missing earlier evidence')
    for tag, item in earlier.items():
        require(tag == 'guarded-01/checkpoint' or re.fullmatch('[a-z0-9-]+', tag), 'Wrong attempt id')
        require(item['files'] and all(map(valid_hash, item['files'].values())), 'Incomplete attempt')
        if logs is not None:
            _verify_files(logs if tag == 'execution' else logs / tag, item['files'])
    if logs is None:
        return
    original = logs / 'window-legacy-layers-01'
    rejected = load(original / 'witness.json')
    require(not rejected['pass'] and rejected['cases'] == 51 and rejected['returncode'] == 0
            and rejected['processes']['import_drift'] and load(original / 'end.json')['group_gone'],
            'Missing earlier window import mismatch')
    _verify_files(original, rejected['files'])
    initial = logs / 'doom-mouse-button-native-direct-01'
    mouse = load(initial / 'witness.json')
    require(not mouse['pass'] and not mouse['processes']['counts']
            and mouse['failure'] == 1 and mouse['error'] == 1
            and load(initial / 'end.json')['group_gone'], 'Initial game setup changed')
    report_id = earlier['doom-qemu-only-direct-01']['files']['results.xml']
    frame = load(logs / 'hud-precondition-01.log')
    budget = frame['budget']
    require(frame['junit'] == report_id and valid_hash(frame['capture']) and frame['pixels'] == [720, 400]
            and frame['keyboard_events'] == 0 and not frame['guest_timed_out']
            and budget['requested_delta_ns'] == budget['elapsed_ns'] == 40_000_000_000
            and budget['stopped_ns'] == budget['deadline_ns'] == budget['fired_ns'],
            'Missing early HUD capture')
    # The first load-menu check failed before Enter, despite on-time F3 events.
    menu_id = 'doom-existing-saves-native-direct-01'
    menu = load(logs / 'save-menu-01.log')
    frames = menu['frames']
    require(menu['junit'] == earlier[menu_id]['files']['results.xml']
            and load(logs / menu_id / 'witness.json')['failure'] == 1
            and load(logs / menu_id / 'end.json')['group_gone']
            and frames['before-load'] != frames['preload-shot'] == frames['load-menu']
            and all(valid_hash(f[k]) for f in frames.values() for k in ('screen', 'status'))
            and [b['elapsed_ns'] for b in menu['budgets']] == [40_000_000_000, 700_000_000, 700_000_000]
            and [p['key'] for p in menu['inputs']] == ['ctrl', 'f3']
            and all(p['state'] == 'dispatched' and p['hold'] == 80
                    and [edge['down'] for edge in p['edges']] == [True, False]
                    and all(e['deadline_ns'] == e['dispatch_ns'] for e in p['edges']) for p in menu['inputs']),
            'Missing original menu non-response')
    startup = load(logs / 'doom-startup-01.log')
    first_restore = 'doom-fresh-process-checkpoint-native-direct-01'
    require(startup['doom-qemu-only-direct-01']['capture'] == frame['capture'] == startup[first_restore]['capture']
            and startup[menu_id]['capture'] == frames['before-load']['screen']
            and not load(logs / first_restore / 'witness.json')['pass']
            and load(logs / first_restore / 'end.json')['group_gone'], 'Changed failure before first restore')
    for tag, stop in startup.items():
        require(stop['junit'] == earlier[tag]['files']['results.xml'] and not stop['timed_out']
                and not stop['overshoot_ns'] and stop['elapsed_ns'] == 40_000_000_000
                and stop['after']['instructions'] - stop['before']['instructions'] == stop['instructions'] == 312_500_000
                and stop['after']['virtual_ns'] - stop['before']['virtual_ns'] == stop['elapsed_ns'],
                'Wrong first startup observation')
    counted = report['profiles']['counted-step-owned']['direct']
    for phase in ('prepare', 'check'):
        receipt = load(logs / 'counted-live' / f'offline-{phase}.log')
        require(receipt['execution'] == 'not-started' and receipt['mode'] == phase
                and receipt['passed'] is True and receipt['commit'] == SOURCE
                and receipt['pending_sha256'] == counted['manifest'], 'Unmatched Linux preflight')
    for kind in ('alias', 'tsr'):
        failed = earlier[f'checkpoint-{kind}-paired-layers-01']['files']
        verify_shutdowns(load(logs / f'{kind}-layers-failure.log'), failed['inputs.json'],
                         failed['results.xml'], failed['end.json'], failed=True, aliases=kind == 'alias')
    first = logs / 'guarded-01/checkpoint'
    progress, ownership = load(first / 'progress.json'), load(first / 'ownership.json')
    attempt, approval = load(first / 'started.lock'), load(logs / 'scene-checkpoint-decision.json')
    manifest = earlier['guarded-01/checkpoint']['files']['pending.json']
    require(progress == dict(cases=[], owners=[], probes=0, starts=0)
            and approval['input_sha256'] == attempt['input_sha256'] == manifest
            and approval['source_commit'] == attempt['commit'] == SOURCE
            and attempt['decision_sha256'] == earlier['execution']['files']['scene-checkpoint-decision.json']
            and manifest != report['profiles']['checkpoint-script-native']['direct']['manifest']
            and ownership['group_gone'] and ownership['leader_reaped']
            and not ownership['normal_exit'] and ownership['worker_exit'] != 0
            and load(first / 'failure.json')['primary'], 'Invalid initial collection failure')
    diagnostics = load(logs / 'dosbox-startup-diagnostics.log')
    require(set(diagnostics) == {'core-legacy-layers-01', 'public-call-paired-layers-proof02'},
            'Missing reference launch history')
    for tag, info in diagnostics.items():
        base = logs / tag
        witness = load(base / 'witness.json')
        require(not witness['pass'] and witness['files']['results.xml'] == info['junit']
                == earlier[tag]['files']['results.xml'], 'Missing failed reference JUnit')
        name = f"process-{info['leader']}.jsonl"
        events = _lines(checked(base, name, witness['files'][name]))
        end = load(base / 'end.json')
        require(end['group_gone'] and end['leader_reaped'] and end['returncode'] != 0
                and end['leader'] == end['group'] == info['leader'] == info['group']
                and any(e.get('role') == 'reference' and e['child'] == info['pid']
                        and e['sha256'] == info['reference'] for e in events),
                'Unbound reference failure')


def verify_vendor(report, plan, logs, root):
    measures = report['measurements']
    profiles = report['profiles']
    requirements = {c['id']: c['existing_test_sets'] for c in plan['required_campaigns']}
    proof = {}
    for label, expected in (('vendor_profiles_desqview', (10, 3, 7)), ('vendor_profiles_v86', (19, 8, 10))):
        result = measures[label]
        require((result['profiles'], result['paired_origins'], result['roots_at_launch']) == expected
                and expected[0] == len(result['roots_after_launch']) + expected[2], 'Wrong package origin count')
        for name in requirements[result['group']]:
            for row in profiles[name].values():
                if 'root_check' not in row:
                    require(row['origin'] == 'staged', 'Missing source root check')
                    proof[row['id']] = row
    v86 = measures['v86_current_services_and_ledgers']
    require(v86['servers'] == 8 and v86['server_stderr_bytes'] == 0
            and v86['server_stderr_sha256'] == digest([sha(b'')] * 8)
            and v86['services'] == 4 and v86['ledgers'] == 24 and v86['ems_cuts'] == 8,
            'Incomplete V86 service or server result')
    later = measures['vendor_profiles_v86']['postcheck']
    require(later == measures['vendor_profiles_desqview']['postcheck'] and len(proof) == 10,
            'Missing post-run package evidence')
    if logs is None:
        return
    check = load(checked(logs, 'installed-roots.log', later))
    require(check['kind'] == 'post-run cold lookup' and check['products'].keys() == _PRODUCT.keys()
            and check['artifacts'] == report['artifact_manifest'] and len(check['members']) == 14,
            'Incomplete post-run lookup')
    for name, product in check['products'].items():
        path = name + '/__init__.py'
        require(product['file'] == path and any(k.startswith(name + '-') and k.endswith('.whl')
                and v == product['wheel'] for k, v in report['artifacts'].items()), 'Wrong wheel identity')
        checked(root, _PRODUCT[name] + '/' + path, product['entry'])
    for tag, row in proof.items():
        pair = check['members'][tag]
        meta = load(checked(logs / tag, 'inputs.json', pair['inputs']))
        env = meta['environment']
        require(pair == dict(inputs=row['manifest'], witness=row['evidence'])
                and check['python'] == meta['python'] and check['observer'] == meta['observer']
                and env['PYTHONNOUSERSITE'] == '1' and env['PYTHONPATH'] == check['pythonpath']
                and check['paths'] == {k: env['QDU_STAGE'] + '/' + k + '/__init__.py' for k in _PRODUCT},
                'Unmatched package lookup')
    for row in profiles['v86-manager-recovery-native'].values():
        d = logs / row['id']
        capture = _lines(d / 'manager-streams.jsonl')
        require(len(capture) == 2 and {v['manager'] for v in capture} == {'qemm', 'jemmex'}
                and digest([v['node'] for v in capture]) == row['nodes']
                and all(v['node'].endswith('[' + v['manager'] + ']')
                        and v['writer'] == v['reader'] == dict(size=0, sha256=sha(b'')) for v in capture),
                'Missing CLI stream evidence')


def verify_paging(report, logs, root):
    pm = report['measurements']['layers_paged_restore']
    require(pm['stages'] == 5 and valid_hash(pm['qualification']) and valid_hash(pm['companion']),
            'Invalid protected runtime proof')
    if logs is None:
        return
    d = logs / 'pm-receipt-01'
    verified = load(checked(d, 'verified.json', pm['companion']))
    _verify_files(d, verified['files'])
    meta, obs, end = (load(d / key) for key in ('profile.json', 'qualification.json', 'end.json'))
    _source_pins(root, meta['tests'])
    previous = report['profiles']['clock-input-legacy']['layers']
    target = 'tests/test_protected_runtime_native.py::test_real_paged_runtime_live_ram_edit_and_full_checkpoint'
    require(meta['source'] == SOURCE and meta['tree'] == TREE and previous['evidence'] == meta['prior']
            and verified['files']['qualification.json'] == pm['qualification']
            and verified['reference'] == obs['backend_sha256'] == previous['inputs']['FDISBULL_DOSBOX']
            and verified['fixture'] == obs['fixture_sha256'] and verified['modules'] == 103
            and xml_nodes(d / 'results.xml')[0] == [target]
            and target in xml_nodes(logs / previous['id'] / 'results.xml')[0]
            and end['leader_reaped'] and end['group_gone'] and not end['signals'],
            'Detached or incomplete protected runtime evidence')
    stages = obs['stages']
    require(obs['success'] and len(stages) == verified['stages'] == 5
            and stages[1]['protected_trace_records'] == 8 and stages[2]['old_binding_invalidated']
            and stages[2]['restored_cpu_and_context_verified'] and stages[3]['resumed_paged_program']
            and stages[4]['restored_program_returned_to_real_mode'] and stages[4]['stage_hex'] == '02',
            'Protected runtime observations changed')


def verify_instrumentation(report, logs):
    # Code is kept as non-executed text by content hash in the private logs.
    files = report['support']['instrumentation']
    pins = set(files.values())
    require(pins and all(map(valid_hash, pins)), 'Missing controller identities')
    if logs is not None:
        for pin in pins:
            checked(logs / 'instrumentation', pin + '.log', pin)
    observers = {digest({Path(f).name: h for f, h in files.items() if Path(f).parent == Path(name)})
                 for name in ('observer', 'observer7')}
    for label, roles in report['profiles'].items():
        for row in roles.values():
            if 'supplied_by' in row:
                continue
            if row['id'] in GUARDED:
                if logs is not None:
                    pending = load(checked(logs / row['id'], 'pending.json', row['manifest']))
                    code = pending['owner'] if row['id'] == 'counted-live' else pending['controller']
                    require(set(code.values()) <= pins, 'Missing supervised producer source')
                continue
            require({row['controller'], row['observer']} <= pins and row.get('observer_code') in observers,
                    f'Missing measurement code for {label}')
            if logs is not None:
                inputs = load(checked(logs / row['id'], 'inputs.json', row['manifest']))
                require(set(inputs.get('supplement', {}).values()) <= pins
                        and ('shutdown_reader' not in inputs or inputs['shutdown_reader'] in pins),
                        f'Unverified companion code for {label}')


def verify_default_history(report, previous):
    """Check separate installation and omitted-backend runs on this exact source."""
    checks = report['support']['default']
    require(set(checks['game_records']) == {'implicit', 'layers', 'stable', 'linux'},
            'Incomplete comparison of new DOS launches')
    if previous is None:
        return
    package, linux = 'package-checks/', 'linux-offline-arm64/'
    cases = []
    for host, install, tests in (
            ('macOS', package + 'install-25fd7811-mac.log', 'mac-source/mac-25fd7811-defaultnative01.xml'),
            ('Linux', linux + 'default-25fd7811-01/profile.log', linux + 'default-25fd7811-01/default.xml')):
        receipt = checks['installed'][host]
        build = load(checked(previous, install, receipt['install']))
        policy = build['review']
        require(build['source_commit'] == SOURCE and build['archive_sha256'] == receipt['client']
                and build['verified_members'] == {'fdisbull': 1033, 'fdisbull-core': 5, 'fdisbull-player': 14}
                and policy == dict(automatic_runtime_fallback=False, default_backend='qemu-dos',
                    dosbox_removal_permitted=False, eligible_for_review=False,
                    open_campaigns=7, open_groups=18, open_operations=145, release_authorized=False,
                    reviewed_base='291f11df54fec361d86d6212fd78b4bb7c896ce9', reviewed_default_backend='dosbox'),
                'Unexpected installed candidate or policy')
        names, props = xml_nodes(checked(previous, tests, receipt['junit']))
        routes = sorted({v for group in props for k, v in group if k == 'route'})
        fields = {k: v for group in props for k, v in group}
        require(len(names) == receipt['tests'] == 19
                and receipt['routes'] == routes == ['debug', 'fdisbull-dos', 'serve', 'z-controller']
                and {v for group in props for k, v in group if k == 'tail_cp437'} == {'20202f58202022434146902020'}
                and fields['after_restore'] == fields['exit_code'] == '37', 'Changed default launch observations')
        cases.append(sorted(n.split('::')[-1] for n in names))
    require(cases[0] == cases[1], 'Default installation selections differ')
    for role, record in checks['game_records'].items():
        name = (linux + 'default-games-25fd7811-01/games.log' if role == 'linux'
                else package + f'default-games-25fd7811-{role}-01-mac.log')
        path = checked(previous, name, record['report'])
        *runs, detail = [json.loads(s) for s in path.read_text().splitlines() if s.startswith('{')]
        require(detail['producer'] == record['producer'] and len(runs) == detail['runs'] == 3
                and detail['legacy_loaded'] is (role in ('layers', 'stable'))
                and detail['backend'] == ('implicit' if role == 'linux' else role)
                and all(r['exit_code'] == 0 and r['owner_reaped'] and r['unchanged'] for r in runs)
                and [len(r['observations']) for r in runs] == [7, 8, 8]
                and [r['target'] for r in runs] == ['ATTT.COM', 'DICE.COM', 'SNAKE.EXE']
                and digest(runs) == checks['comparisons'], 'Different application observations')


def verify_support(report, logs):
    proof = report['support']
    package_hashes = {k: v for k, v in report['artifacts'].items() if k.endswith('.whl')}
    require(len(package_hashes) == 3 and all(map(valid_hash, package_hashes.values())), 'Missing wheel')
    linux, console, windows = (proof[k] for k in ('linux_display', 'console', 'windows'))
    require(linux['tests'] == 1 and linux['imports'] == 86 and valid_hash(linux['cleanup'])
            and linux['linux_case'] == 'tests/test_dosbox_window.py::test_window_requires_display_on_linux_when_no_driver_is_selected',
            'Missing Linux display refusal')
    if report['profiles']['window-legacy']:
        display = report['profiles']['window-legacy']['layers']
        require(display['tests'] == 51 and display['linux_display'] == digest(linux),
                'Missing platform-specific display result')
    require(console['tests'] == 1 and console['imports'] == 201 and console['sum'] == 197
            and console['cp437_tail'] == '20202d702020434146902e54585420' and valid_hash(console['process_sha256'])
            and valid_hash(console['server_imports_sha256']), 'Missing installed console evidence')
    win = windows['profiles']
    require(windows['loaded'] == 153 and windows['historical_unchanged_count'] == 5
            and len(windows['unloaded_historical']) == 5 and valid_hash(windows['first_failure']),
            'Incomplete Windows comparison')
    for profile in (linux, console, win['pe32'], win['win16']):
        require(profile['wheels_sha256'] == digest(package_hashes), 'Mismatched installation')
    for name, count, checks in [('pe32', 1, 18), ('win16', 23, 21)]:
        row = report['profiles']['windows-' + name]['direct']
        evidence = win[name]
        require(row['junit'] == evidence['junit'] and evidence['tests'] == count and evidence['checks'] == checks
                and row['imports'] == evidence['imports_sha256'] and evidence['qemu_sha256'] in row['inputs'].values()
                and valid_hash(evidence['runtime_sha256']), 'Incomplete Windows profile')
        if logs is not None:
            checked(logs / row['id'], 'windows-0.log', evidence['qualification'])
    require(win['win16']['delivered'] == [7, 9] and win['win16']['step'] == 'ne:2:0xa5bd'
            and win['win16']['checkpoint_owners'] == 3, 'Missing Win16 continuation')
    previous = proof['default']
    require(previous['observations'] == 23 and previous['owners'] == 12
            and {s['tests'] for s in previous['installed'].values()} == {19}
            and set(previous['installed']) == {'macOS', 'Linux'}, 'Missing earlier default comparison')
    if logs is not None:
        checked(logs, 'artifacts-25fd7811.log', report['artifact_manifest'])
        checked(logs / 'windows-win16-direct-01', 'windows-0.log', windows['first_failure'])
        checked(logs / 'window-linux-arm64-01', 'results/results.xml', linux['junit'])
        checked(logs / 'window-linux-arm64-01', 'cleanup.log', linux['cleanup'])
        checked(logs / 'consumer-console-02', 'results.xml', console['junit'])
        checked(logs / 'consumer-console-02', 'verified.json', console['verified'])


def historical_nodes(root, expected):
    """Hash regular XML files below the given root. Parse only pinned reports."""
    found = {}
    for path in root.rglob('*.xml'):
        if not path.is_file() or path.resolve() != path:
            continue
        key = sha(path.read_bytes())
        if key not in expected or key in found:
            continue
        previous_window = key == 'a6fdc11fa74d29dce53e5c43a3ca0599dade4d87d6f07f0fdc6c196d091ea242'
        found[key] = xml_nodes(path, previous_window=previous_window)[0]
    require(found.keys() == expected, 'Missing original JUnit evidence')
    return found


def prior_roles(report, ledger, plan):
    """Tie each earlier JUnit to its producer, import origin and selection."""
    sources = list(ledger['surface_reviews'].values())
    sources.extend(c['review'] for c in ledger['required_campaigns'])
    prior = {name: {mode: set() for mode in modes} for name, modes in report['roles'].items()}
    for source in sources:
        for role, run in source.get('runs', {}).items():
            names = run['selection']
            for name in ([names] if isinstance(names, str) else names):
                modes = prior[name]
                if set(modes) == {'direct', 'reverse'}:
                    require(name == 'checkpoint-producer-native' and role in ('image-first', 'image-reverse'),
                            'Unknown substitution test')
                    mode = 'reverse' if role == 'image-reverse' else 'direct'
                elif set(modes) == {'stable', 'layers'}:
                    mode, = [m for m in modes if source['inputs'].get(m) and source['inputs'][m] == run['dosbox']]
                else:
                    # The remaining roles use a single producer, sometimes
                    # repeated with the checkout and the installed package.
                    mode, = [m for m in modes if m.endswith('/source') == (run.get('origin') == 'source')]
                prior[name][mode].add(run['junit_sha256'])
    windows, = [c for c in plan['required_campaigns'] if c['id'] == 'windows-shared-core-regression']
    for label, profile in windows['review']['profiles'].items():
        prior[label]['direct'].add(profile['junit_sha256'])
    return prior


def verify_prior(report, ledger, plan, previous, suites, missing):
    prior = prior_roles(report, ledger, plan)
    pins = [values for modes in prior.values() for values in modes.values()]
    expected = set().union(*pins)
    require(len(expected) == 229 and len(pins) == 233 and all(pins), 'Unexpected baseline')
    history = historical_nodes(previous, expected) if previous is not None else None
    compared = set()
    for label, variants in report['profiles'].items():
        args = plan['test_sets'][label]['argv'][4:]
        include = [s for s in args if '.py' in s and not s.startswith('-')]
        exclude = [s.partition('=')[2] for s in args if s.startswith('--deselect=')]
        for mode, profile in variants.items():
            require(profile['prior'].keys() == prior[label][mode], f'Wrong previous role for {label}/{mode}')
            for pin, details in profile['prior'].items():
                if 'delta' not in details:
                    require(details['nodes'] == profile['nodes'], f'Unexpected node order for {label}')
                if history is None:
                    continue
                compared.add(pin)
                old = [n for n in history[pin] if not any(n.startswith(skip) for skip in exclude)
                       and any(n == arg or n.startswith((arg + '::', arg + '[')) for arg in include)]
                new = suites[profile['id']]
                if label == 'protected-doom-code-native':
                    new = [profile['selected_node']]
                require(len(old) == details['tests'] and digest(old) == details['nodes'],
                        f'Original nodes differ for {label}')
                removed, added = set(old) - set(new), set(new) - set(old)
                delta = dict(missing=sorted(removed), added=sorted(added))
                require(details.get('delta') == (delta if removed or added else None),
                        f'Original case comparison changed for {label}')
                require([n for n in old if n not in removed] == [n for n in new if n not in added],
                        f'Common cases reordered for {label}')
    if history is not None and not missing:
        require(compared == expected, 'Incomplete original report comparison')
    return len(history) if history is not None else 0, len(compared)


def prior_coverage(label, mode, record):
    require(record['prior'], 'Missing prior case set')
    for original, summary in record['prior'].items():
        require(valid_hash(original) and valid_hash(summary['nodes']), 'Missing earlier JUnit or nodes')
        count = summary['tests']
        if 'delta' in summary:
            required = 'layers' if label in ('movement-native', 'consumers-host') else 'direct'
            require(mode == required, f'Unreviewed change to {label}/{mode}')
            delta = summary['delta']
            require(set(delta) == {'added', 'missing'} and digest(delta) == DELTA_SHA256.get(label),
                    f'Unreviewed case changes for {label}')
            count += len(delta['added']) - len(delta['missing'])
        require(count == record['tests'], f'Unexpected count for {label}')


def verify_profiles(report, plan, logs, source_root, *, capture=None):
    roles = report['roles']
    profiles = report['profiles']
    required = {s for field in ('work_groups', 'required_campaigns') for group in plan[field]
                for s in group['existing_test_sets']}
    require(len(required) == 192 and required == profiles.keys() == roles.keys(), 'Wrong selection inventory')
    require(digest(roles) == ROLE_SHA256 and sum(map(len, roles.values())) == 233,
            'The selection roles differ from the reviewed plan')
    suites, seen = {}, set()
    for label, variants in profiles.items():
        require(set(variants) <= set(roles[label]) and roles[label], f'Wrong producer for {label}')
        for mode, record in variants.items():
            tag = record['id']
            if label == 'protected-doom-code-native':
                # The plan names a specific case supplied by the complete native game run.
                supplied = profiles['doom-qemu-only']['direct']
                node = plan['test_sets'][label]['argv'][-1]
                require(mode == 'direct' and record['supplied_by'] == 'doom-qemu-only'
                        and tag == supplied['id'] and record['junit'] == supplied['junit']
                        and record['selected_node'] == node and record['nodes'] == digest([node])
                        and record['tests'] == 1, 'Wrong selected protected-code case')
                prior_coverage(label, mode, record)
                continue
            require(tag not in seen and record['tests'] > 0, f'Reused run or empty selection for {label}')
            seen.add(tag)
            require(('paired_owners' in record) == (label == 'checkpoint-snake-rpc-paired'),
                    'Unexpected receiver evidence')
            require(('capture_wrapper' in record) == (label == 'audio-paired'),
                    'Unrecognized capture wrapper')
            if tag in LIMITED_PROFILES:
                witness, flag, explanation = LIMITED_PROFILES[tag]
                require(record['evidence'] == witness and record['limited_role'] == [flag, explanation],
                        'Wrong scope for a role with additional review')
            else:
                require('limited_role' not in record, 'Unreviewed role exception')
            prior_coverage(label, mode, record)
            if mode.endswith('/source') and mode[:-7] in variants:
                staged = variants[mode[:-7]]
                for field in ('sources', 'inputs', 'settings', 'nodes', 'normalized_imports', 'imports_with_children'):
                    require(record[field] == staged[field], f'{label} mirror differs in {field}')
            if tag in GUARDED:
                require((record['tests'], record['owners']) == GUARDED[tag], f'Wrong ownership for {tag}')
            else:
                require(record['artifacts'] == report['artifact_manifest'], 'Mixed distributions')
                require(tag.startswith(label + '-' + mode.partition('/')[0] + '-'), f'Wrong role for {label}')
                require((record['origin'] == 'source') == mode.endswith('/source'), 'Wrong distribution origin')
                require(valid_hash(record['processes']) and valid_hash(record['sources'])
                        and valid_hash(record['imports_with_children']), 'Incomplete source or cleanup record')
            for field in ('nodes', 'junit', 'controller', 'manifest', 'evidence', 'imports', 'properties', 'anchors'):
                require(valid_hash(record[field]), f'Missing {field} for {tag}')
            require(all(valid_hash(v) for v in record['inputs'].values()), f'Incomplete input pin for {tag}')
            if not record['modules']:
                require(label in ('raster-proof-host', 'sync-pio-native', 'offline-client-native'),
                        f'No application import in {tag}')
            if logs is not None:
                suites[tag] = read_run(logs, record, label, mode, source_root)
    if logs is not None:
        if profiles['protected-doom-code-native']:
            focused = profiles['protected-doom-code-native']['direct']
            require(suites[focused['id']].count(focused['selected_node']) == 1,
                    'The protected capture must occur exactly once')
        verify_anchors(profiles, report['operations'], suites)
        if capture is not None:
            capture.update(suites)
    return {name for name, observed in profiles.items() if set(roles[name]) != set(observed)}


def verify_decisions(report, plan, ledger, missing):
    """A group needs complete direct evidence and a separately recorded decision."""
    rows = report['operations']
    groups = {g['id']: g for g in plan['work_groups']}
    campaigns = {c['id']: c for c in plan['required_campaigns']}
    owner = {op: name for name, g in groups.items() for op in g['surface_ids']}
    require(len(groups) == 18 and groups.keys() == report['groups'].keys(), 'Wrong group list')
    require(len(campaigns) == 7 and campaigns.keys() == report['campaigns'].keys(), 'Wrong campaign list')
    require(len(owner) == 145 == sum(len(g['surface_ids']) for g in groups.values())
            and owner.keys() == rows.keys(), 'Incomplete or duplicate operations')
    inventory = {r.get('id', r.get('method')): r for key in ('public_methods', 'rpc_methods', 'extra_surfaces')
                 for r in ledger[key]}
    require(owner.keys() == inventory.keys(), 'Wrong operation list')
    for name, row in rows.items():
        g = owner[name]
        original = {k: v for k, v in inventory[name].items() if k not in ('qualification', 'review_sha256')}
        require(digest(original) == row['contract'] == ledger['surface_reviews'][g]['contracts'][name]['row_sha256'],
                f'Contract changed for {name}')
        require(row['group'] == g and row['checks'] and row['direct']
                and row['direct'].keys() <= set(groups[g]['existing_test_sets']), f'Missing direct test for {name}')
        for selector, functions in row['direct'].items():
            targets = {s.partition('::')[0] for s in plan['test_sets'][selector]['argv']}
            require(functions and all(t.partition('::')[0] in targets for t in functions),
                    f'Unselected test for {name}')
    conclusions = {**report['groups'], **report['campaigns']}
    require(all(measure['group'] in conclusions and valid_hash(measure['observations'])
                for measure in report['measurements'].values()), 'Unbound measurement')
    previous = {item['id']: item['review'] for item in ledger['required_campaigns']}
    for group, detail in conclusions.items():
        declared = groups.get(group) or campaigns[group]
        prior = ledger['surface_reviews'][group] if group in groups else previous[group]
        dependencies = set(declared.get('depends_on', [])) | set(prior.get('dependencies', {}))
        if group == 'hardware-driver-campaigns':
            dependencies.update(campaigns)
        require(sorted(dependencies) == detail['requires'], f'Wrong dependencies for {group}')
        require(detail['selection'] == digest(declared), f'Changed profile declaration for {group}')
        require(detail['status'] in ('open', 'qualified') and detail['scope'], f'Incomplete review of {group}')
        scope = prior.get('scope', prior.get('review', {}).get('scope'))
        if group == 'windows-shared-core-regression':
            scope = 'selected Windows PE32 and Wine Win16 shared-core paths'
        measures = {key: row for key, row in report['measurements'].items() if row['group'] == group}
        require(scope == detail['scope'] and detail['prior'] == digest(prior), f'Wrong prior scope for {group}')
        require(detail['outcomes'] == sorted(measures), f'Wrong measurement set for {group}')
        evidence = dict(source=SOURCE, tree=TREE, plan=report['plan'], selection=digest(declared),
                        scope=scope, requires=sorted(dependencies), measurements=measures, prior=digest(prior),
                        profiles={label: digest(report['profiles'][label])
                                  for label in declared['existing_test_sets']},
                        operations={name: digest(rows[name]) for name, g in owner.items() if g == group})
        require(digest(evidence) == detail['evidence'], f'Changed supporting evidence for {group}')
        require((detail['status'] == 'open') == bool(detail['holds']), f'Unexplained status for {group}')
        require(type(detail['independent']) is bool and detail['independent'] == bool(detail['review']),
                f'Missing review statement for {group}')
        if detail['status'] == 'qualified':
            require(measures and 'game_continuation_difference' not in measures,
                    f'Missing or conflicting outcomes for {group}')
            require(not missing.intersection(declared['existing_test_sets']), f'Missing evidence for {group}')
            require(detail['independent'] is True and detail['review'] and not detail['holds'],
                    f'Incomplete independent decision for {group}')
            for dep in detail['requires']:
                require(conclusions[dep]['status'] == 'qualified', f'Unreviewed dependency of {group}')
            for operation in declared.get('surface_ids', ()):
                require(rows[operation]['asserted_cases'] > 0 and rows[operation]['observed_variants'] > 0,
                        f'No matched cases for {operation}')
    return sorted(n for n in rows if conclusions[owner[n]]['status'] == 'open')


def verify_game_timing(report, ledger, logs):
    """Compare cold minus original. The historical validator pins a different observation."""
    key = 'cold-restore-and-epoch'
    timing = report['measurements'].get('candidate_game_restores')
    require(timing or report['campaigns'][key]['status'] == 'open', 'Missing checkpoint timing')
    if not timing:
        return
    old, = [c['review'] for c in ledger['required_campaigns'] if c['id'] == key]
    reference, = old['observations']['clock']
    require(reference['final_delta'] == {'virtual_ns': 464640, 'instruction_count': 3630}
            and reference['arrival_bios_differences'] == 1 and reference['common_tics'] == 22
            and timing['group'] == key and timing['historical_rule_matched'] is False,
            'The prior clock measurement did not transfer')
    ordinary = timing['ordinary']
    require(ordinary['ticks'] == [502, 520, 542] and ordinary['shared'] == 23
            and (ordinary['final_ns'], ordinary['final_instructions']) == (-944512, -7379)
            and timing['clock_fields'] == ['address_state', 'instruction_pointer', 'linear_pc', 'registers'],
            'Wrong ordinary clock observation')
    for name, label, clock in (
        ('ordinary', 'doom-fresh-process-checkpoint-native', True),
        ('leveltime', 'doom-leveltime-checkpoint-native', False),
        ('sync_tick', 'doom-sync-pio-native', False),
        ('sync_clock', 'doom-sync-pio-native', True),
    ):
        item = timing[name]
        start, observed, end = item['ticks']
        exact = name != 'ordinary'
        require(start < observed <= end == start + 40 and item['shared'] == end - observed + 1
                and item['arrival_bios_difference'] == 0 and item['exact_700ms'] is exact,
                'Incomplete game arrival series')
        if exact:
            require(item['final_ns'] == item['final_instructions'] == item['peak_ns'] == item['peak_instructions'] == 0,
                    'Unexpected time or instruction difference in an exact run')
        if logs is None:
            continue
        profile = report['profiles'][label]['direct']
        path = logs / profile['id']
        witness = load(checked(path, 'witness.json', profile['evidence']))
        cut = 'clock-selected' if clock else 'before-leveltime-increment'
        runs = [load(checked(path / 'reports', file, pin)) for file, pin in witness['reports'].items()
                if Path(file).name == 'fresh-process-result.json']
        record, = [r for r in runs if r['checkpoint_cut'] == cut]
        a, b = record['origin_forward'], record['forward']
        timed = record['continuation_comparison']
        require(record['origin_leveltime_after_budget'] == record['cold_leveltime_after_budget'] == observed
                and record['target_leveltime'] == end and record['restored_ammo'] == 50 and a['ammo'] == b['ammo'] == 49
                and a['key_dispatch'] == b['key_dispatch'] and [e['down'] for e in a['key_dispatch']] == [True, False]
                and a['clock']['elapsed_ns'] == b['clock']['elapsed_ns'] == 700000000
                and a['normalized_frame_sha256'] == b['normalized_frame_sha256'] and not timed['pixels']['pixels']
                and timed['bounded_continuation'] and timed['exact_continuation'] is exact
                and sorted(k for k in timed['cpu_equal'] if a['cpu'][k] != b['cpu'][k])
                == ([] if exact else timing['clock_fields']), 'Changed 700 ms result')
        u, v = record['origin_leveltime_landmark'], record['cold_leveltime_landmark']
        landmark = record['leveltime_landmark_comparison']
        require(landmark['exact_state_match'] and u['leveltime'] == v['leveltime'] == end
                and all(u[k] == v[k] for k in ('pc', 'stack', 'source_location', 'code_hex', 'normalized_frame_sha256', 'ammo'))
                and all(u['cpu'][k] == v['cpu'][k] for k in landmark['cpu_equal']), 'Changed final landmark')
        common = []
        for tick, left, right in zip(range(observed, end + 1), u['arrivals'], v['arrivals'], strict=True):
            require(left['tick'] == right['tick'] == tick and left['cpu_sha256'] == right['cpu_sha256']
                    and left['bios_ticks'] == right['bios_ticks'], 'Changed shared tick')
            common.append(dict(tick=tick, cpu_equal=True, bios_ticks_equal=True,
                               virtual_ns=right['virtual_ns'] - left['virtual_ns'],
                               instruction_count=right['instruction_count'] - left['instruction_count']))
        require(landmark['arrivals'] == dict(common=common, origin_only=[], cold_only=[]),
                'Inconsistent arrival comparison')
        for attr, suffix in (('virtual_ns', 'ns'), ('instruction_count', 'instructions')):
            require(landmark['offset'][attr] == common[-1][attr] == item['final_' + suffix]
                    and max(abs(x[attr]) for x in common) == item['peak_' + suffix], 'Changed arrival difference')


def verify_independence(report, logs, root, complete):
    """The extra runs measure PATH isolation without replacing any of the original decisions."""
    complete = complete or report['campaigns']['real-game-comparison']['status'] == 'qualified'
    proof = report['support'].get('standalone')
    if proof is None:
        require(not complete, 'Missing isolated game review')
        return 0
    payload = proof['payload']
    controls = payload['controls']
    require(digest(payload) == proof['evidence'] and valid_hash(payload['observations'])
            and controls.keys() == set(CONTROL_LABELS)
            and (not complete or (proof['independent'] and proof['review'])), 'Unreviewed game isolation')
    labels = CONTROL_LABELS + ISOLATED_LABELS
    selected = {k: report['profiles'][k]['direct'] for k in labels}
    require(payload['tests'] == sum(r['tests'] for r in controls.values()) == 26
            and payload['selected'] == {k: r['evidence'] for k, r in selected.items()}, 'Wrong isolation coverage')
    same = ('origin', 'nodes', 'tests', 'settings', 'sources', 'artifacts', 'observer', 'observer_code',
            'inputs', 'normalized_imports', 'anchors')
    for label, old in selected.items():
        row = controls.get(label, old)
        require(row['origin'] == 'staged' and 'FDISBULL_QEMU_DOS' in row['inputs']
                and not any('DOSBOX' in k for k in row['inputs']) and row['children'].get('qemu', 0) > 0
                and set(row['children']) <= {'python', 'tool', 'qemu', 'qemu_img'}, 'Unexpected game process')
        if label in controls:
            require(row['id'] == label + '-direct-standalone' and row['evidence'] != old['evidence']
                    and all(row[k] == old[k] for k in same)
                    and row['controller'] == report['support']['instrumentation']['qual18.py']
                    and 'limited_role' not in row and 'child_scope' not in row, 'Changed isolated selection')
        if logs is None:
            continue
        meta = load(checked(logs / row['id'], 'inputs.json', row['manifest']))
        env = meta['environment']
        require(env['PATH'] == SYSTEM_PATH and not any('DOSBOX' in name.upper() for name in env),
                'Reference selector or wrong isolated search path')
        if label in controls:
            prior = load(checked(logs / old['id'], 'inputs.json', old['manifest']))
            require(all(meta[k] == prior[k] for k in ('inputs', 'tests', 'python', 'requirements', 'artifacts'))
                    and meta['environment']['QDU_STAGE'] == prior['environment']['QDU_STAGE'],
                    'Isolated game inputs changed')
            read_run(logs, row, label, 'direct', root)
    return payload['tests']


def inspect_review(root, report, logs=None, previous=None):
    verify_source(root)
    require(report['source'] == SOURCE and report['tree'] == TREE, 'Wrong source revision')
    require(report['format'] == 'fdisbull-qemu-default-local-review-1', 'Wrong review format')
    plan = load(checked(root, PLAN, report['plan']))
    ledger = load(checked(root, LEDGER, report['inventory']))
    require(report['policy'] == dict(default='qemu-dos', reviewed_parent='dosbox',
            explicit_recovery=['dosbox', 'dosbox-qemu'], automatic_fallback=False, release=False,
            removal=False), 'The local assessment cannot approve a release, automatic fallback or removal')
    require(set(report['support']) >= {'windows', 'linux_display', 'console', 'default'},
            'Missing independent entrypoint or platform evidence')
    verify_support(report, logs)
    verify_default_history(report, previous)
    verify_history(report, logs)
    verify_instrumentation(report, logs)
    verify_vendor(report, plan, logs, root)
    verify_paging(report, logs, root)
    verify_game_timing(report, ledger, logs)
    require(previous is None or logs is not None, 'Use --logs with --previous-logs')
    suites = {}
    missing = verify_profiles(report, plan, logs, root, capture=suites)
    historical = verify_prior(report, ledger, plan, previous, suites, missing)
    pending = verify_decisions(report, plan, ledger, missing)
    groups = [name for name, item in report['groups'].items() if item['status'] == 'open']
    campaigns = [name for name, item in report['campaigns'].items() if item['status'] == 'open']
    isolated = verify_independence(report, logs, root, not (pending or groups or campaigns or missing))
    return dict(source=SOURCE, scope='local candidate only', cases_checked_from_logs=logs is not None,
                additional_isolated_cases=isolated,
                verified_roles=sum(len(m) for m in report['profiles'].values()),
                required_roles=sum(len(m) for m in report['roles'].values()),
                previous_reports_found=historical[0], previous_reports_checked=historical[1],
                operations=145 - len(pending), groups=18 - len(groups), campaigns=7 - len(campaigns),
                pending_operations=pending, pending_groups=groups, pending_campaigns=campaigns,
                missing_profiles=sorted(missing), policy=report['policy'])


def explain(report, name, ledger=None):
    """Look up an operation, campaign or work group after the complete verification."""
    operation = report['operations'].get(name)
    group = operation['group'] if operation is not None else name
    decisions = {**report['groups'], **report['campaigns']}
    require(group in decisions, 'Unknown operation, group or campaign')
    decision = decisions[group]
    # A group's review is the decision for its operations. Its evidence
    # digest binds every individual mapping and each supplying profile.
    detail = dict(id=name, group=group, decision=decision,
                  dependencies={key: decisions[key]['status'] for key in decision['requires']},
                  observations={key: report['measurements'][key] for key in decision['outcomes']})
    # native-display-window names both a group and its sole operation.
    if group == name:
        detail['operations'] = {key: value['checks'] for key, value in report['operations'].items()
                                if value['group'] == name}
    if operation is not None:
        detail['operation'] = operation
        if ledger is not None:
            entry, = [item for collection in ('public_methods', 'rpc_methods', 'extra_surfaces')
                      for item in ledger[collection] if item.get('method', item.get('id')) == name]
            detail['inventory_contract'] = {k: v for k, v in entry.items()
                                            if k not in ('qualification', 'review_sha256', 'tests')}
        detail['runs'] = {label: {mode: dict(id=row['id'], suite_cases=row['tests'], junit=row['junit'])
                                  for mode, row in report['profiles'][label].items()}
                          for label in operation['direct']}
    return detail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--logs', type=Path, help='Also check the private run logs and exact case bindings')
    parser.add_argument('--previous-logs', type=Path,
                        help='With --logs, compare the 229 historical JUnits to the current selections')
    parser.add_argument('--explain', metavar='ID',
                        help='Show the checked decision and named witnesses for an operation, group or campaign')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        report = load(checked(root, REPORT, REPORT_SHA256))
        result = inspect_review(root, report, args.logs.resolve(strict=True) if args.logs is not None else None,
                                args.previous_logs.resolve(strict=True) if args.previous_logs is not None else None)
        if args.explain is not None:
            result['detail'] = explain(report, args.explain, load(root / LEDGER))
    except (ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError, ET.ParseError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
