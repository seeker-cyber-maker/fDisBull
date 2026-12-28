"""Check local DOS campaigns that combine direct runs and earlier decisions.

The source audit passes its own trusted surface validator as `api`. The installed
command passes the packaged one. Neither path imports code from the audit target.
"""
from importlib.util import find_spec
from pathlib import Path


WINDOWS = 'windows-shared-core-regression'
WINDOWS_BINDING_SHA256 = '47153d63c17c8be38c0f736c3924b104081974ddd522929bd16c8372e4e05e05'


def windows_resources_current(api, binding, package):
    """The Windows guest sources are packaged outside the Python module set."""
    if api.digest(binding) != WINDOWS_BINDING_SHA256:
        return False
    try:
        return all(api._file(package, path) == expected for path, expected in binding['guest_files'].items())
    except (api.StaleReview, OSError):
        return False


COLD = 'cold-restore-and-epoch'
GAMES = 'real-game-comparison'
COMBINED_REVIEWS = {
    COLD: ('selected-dos-cold-restore-and-epoch',
           '817b2867619758caa1f8375b70f4c2f671f7f4a36f807052cca1287ec6b6e9ec'),
    GAMES: ('selected-games-and-audio-with-native-doom',
            'c8eea547c79c5a886754924e6a6e32cbb48277524d8c9810aa9625a704e8c9dc'),
}
_GAME_RESTORES = {
    'game': 'doom-qemu-only', 'clock': 'doom-fresh-process-checkpoint-native',
    'tick': 'doom-leveltime-checkpoint-native', 'sync': 'doom-sync-pio-native',
}
_DIRECT = {
    COLD: {**_GAME_RESTORES, 'audio': 'audio-native'},
    GAMES: {**_GAME_RESTORES, 'game-host': 'doom-inputs-host', 'games': 'real-game-paired',
            'mouse': 'doom-mouse-button-native', 'saves': 'doom-existing-saves-native',
            'exit': 'doom-qemu-pistol-guest-exit-native', 'tone': 'audio-paired'},
}


def _item(table, name):
    item, = [row for row in table['required_campaigns'] if row.get('id') == name]
    return item


def _linked_selections(api, inventory, verified, review, root, plan):
    # Each supplying group must still be effective. Linking only a run name
    # would allow a reviewer to replace its owner or silently change inputs.
    links = review['links']
    api._check(review['dependencies'].keys() == set(review['groups']) | links.keys(),
               'incomplete campaign dependencies')
    selections = set()
    for owner, expected in review['dependencies'].items():
        if owner in api.GROUPS:
            api._current(api.GROUPS[owner].keys() <= verified, 'reopened ' + owner)
            prior = inventory['surface_reviews'][owner]
        else:
            api._check(owner in api.VENDOR_REVIEWS, 'unknown campaign dependency')
            item = _item(inventory, owner)
            api._current(item['qualification'] == 'qualified', 'reopened ' + owner)
            declaration = _item(plan, owner) if plan is not None else None
            status, reason = api.check_vendor(inventory, verified, owner, root=root,
                                              declaration=declaration, plan=plan)
            api._current(status == 'current', f'{owner} is {status} ({reason})')
            prior = item['review']
        api._current(api.digest(prior) == expected, 'replaced ' + owner)
        for label, link in links.get(owner, {}).items():
            run = prior['runs'][label]
            api._check(link == dict(selection=run['selection'], run_sha256=api.digest(run),
                                    junit_sha256=run['junit_sha256']), 'different linked run ' + label)
            selections.add(link['selection'])
    return selections


def _direct_selections(api, name, review, plan):
    runs, inputs = review['runs'], review['inputs']
    expected = _DIRECT[name]
    api._check(runs.keys() == review['observations'].keys() == expected.keys(),
               'incomplete direct campaign evidence')
    builds = review['source_builds']
    api._check(api.digest(builds) == review['packages_sha256']
               and builds.keys() == {r['build'] for r in runs.values()}
               and len({r['junit_sha256'] for r in runs.values()}) == len(runs),
               'incomplete campaign builds or reused report')
    for label, selection in expected.items():
        run = runs[label]
        api._run_result(label, selection, run, review['test_hashes'])
        api._check(run['origin'] == 'staged' and run['import_layer'] == 'wheel'
                   and run['leader_reaped'] is True and run['group_gone'] is True
                   and run['observations_sha256'] == api.digest(review['observations'][label])
                   and run['runtime_sha256'] == api.digest({k: inputs[k] for k in run['inputs']}),
                   'incomplete direct run ' + label)
        if plan is not None:
            argv = plan['test_sets'][selection]['argv']
            api._check(run['files'].keys() == {a.partition('::')[0] for a in argv if a.startswith('tests/')},
                       'incomplete selection ' + selection)
        if label.endswith('host'):
            continue
        processes = run['processes']
        spawns = processes['spawns']
        producer = 'pio' if label == 'sync' else 'qemu'
        api._check(processes['interpreters'] == 1 + spawns.get('python', 0)
                   and spawns['qemu'] > 0 and producer in run['inputs'] and run['qemu'] == inputs[producer],
                   'unexpected native process ' + label)
        if label in ('games', 'tone'):
            role = 'layers' if label == 'games' else 'layers_via_wave_alias'
            api._check(spawns[role] > 0 and run['dosbox'] == inputs['layers'],
                       'unobserved comparison reference')
        else:
            api._check(spawns.keys() <= {'qemu', 'qemu_img', 'python'} and 'dosbox' not in run,
                       'unexpected comparison process')
    return set(expected.values())


def _arrival_timing(api, *, exact, ticks, shared, bios, elapsed_match,
                    final_ns, final_instructions, peak_ns, peak_instructions):
    """Compare cold minus original at the last shared tick. Peaks are absolute."""
    api._check(type(ticks) is list and len(ticks) == 3
               and all(type(v) is int for v in (*ticks, shared, bios, final_ns,
                                               final_instructions, peak_ns, peak_instructions)),
               'invalid restore timing counters')
    saved, observed, target = ticks
    api._check(0 <= saved < observed < target == saved + 40
               and shared == target - observed + 1 and 0 <= bios <= shared,
               'incomplete restore tick coverage')
    api._check(abs(final_ns) <= peak_ns and abs(final_instructions) <= peak_instructions
               and ((final_ns == final_instructions == 0) or final_ns * final_instructions > 0)
               and (peak_ns == 0) == (peak_instructions == 0),
               'inconsistent signed restore drift')
    # Equality at the landmark cannot repair a different CPU at 700 ms.
    api._check(elapsed_match is exact, 'wrong fixed-duration restore classification')
    if exact:
        api._check(bios == peak_ns == peak_instructions == final_ns == final_instructions == 0,
                   'divergent exact restore')


def check_candidate_timing(api, measurement):
    """Validate the published candidate_game_restores summary after receipt binding."""
    cuts = ('ordinary', 'leveltime', 'sync_tick', 'sync_clock')
    api._check(type(measurement) is dict and measurement.keys() == {
        *cuts, 'group', 'observations', 'clock_fields', 'historical_rule_matched',
        'windows', 'capture_sha256',
    }, 'invalid candidate restore measurement')
    captures = measurement['capture_sha256']
    api._check(measurement['group'] == COLD and api._hash(measurement['observations'])
               and type(captures) is list and len(captures) == 2 and captures[0] != captures[1]
               and all(api._hash(v) for v in captures)
               and measurement['clock_fields'] == ['address_state', 'instruction_pointer',
                                                    'linear_pc', 'registers'],
               'changed candidate restore evidence')
    windows = measurement['windows']
    api._check(type(windows) is list and len(windows) == 4, 'missing game clock windows')
    for row in windows:
        api._check(type(row) is list and len(row) == 6 and all(type(v) is int for v in row),
                   'invalid game clock window')
        start, ms, end, ns, instructions, bios = row
        api._check(end > start and instructions > 0 and bios > 0 and 0 <= ns - ms * 1_000_000 <= 20_000_000,
                   'invalid game clock progression')
    api._check(sorted((v[0], v[1]) for v in windows) == [(65, 1800), (70, 300), (70, 900), (70, 1800)],
               'wrong game clock windows')
    for name in cuts:
        row = measurement[name]
        api._check(type(row) is dict and row.keys() == {
            'ticks', 'shared', 'arrival_bios_difference', 'exact_700ms',
            'final_ns', 'final_instructions', 'peak_ns', 'peak_instructions',
        }, 'invalid candidate restore cut')
        _arrival_timing(api, exact=name != 'ordinary', ticks=row['ticks'], shared=row['shared'],
                        bios=row['arrival_bios_difference'], elapsed_match=row['exact_700ms'],
                        final_ns=row['final_ns'], final_instructions=row['final_instructions'],
                        peak_ns=row['peak_ns'], peak_instructions=row['peak_instructions'])

    # Preserve the historical classification without imposing its direction
    # or BIOS mismatch count on a new ordinary observation.
    ordinary = measurement['ordinary']
    historical = ordinary['final_ns'] > 0 and ordinary['arrival_bios_difference'] == 1
    api._check(measurement['historical_rule_matched'] is historical, 'inconsistent historical comparison')


def _restores(api, review):
    facts = review['observations']
    api._check(api.digest(facts['game']['originals']) == review['inputs']['original']
               and review['inputs']['pio'] != review['inputs']['qemu'], 'changed game or restore producer')
    clock, = facts['clock']
    tick, = facts['tick']
    before, timed = facts['sync']
    api._check(clock['cut'] == timed['cut'] == 'clock-selected'
               and tick['cut'] == before['cut'] == 'before-leveltime-increment', 'missing checkpoint cut')
    for cut, exact in ((clock, False), (tick, True), (before, True), (timed, True)):
        api._check(cut['separate_controller'] and cut['source_rebound'] and cut['changed_capture_epoch']
                   and cut['stack_bytes'] == 64 and cut['elapsed_ns'] == 700_000_000
                   and cut['ammo'] == [50, 49] and cut['changed_pixels'] == cut['arrival_cpu_differences'] == 0
                   and cut['exact_final'] is True,
                   'incomplete cold continuation')
        fields = cut['cpu_differences']
        api._check(type(fields) is list and bool(fields) != exact,
                   'wrong fixed-duration CPU differences')
        delta = cut['final_delta']
        _arrival_timing(api, exact=exact, ticks=cut['ticks'], shared=cut['common_tics'],
                        bios=cut['arrival_bios_differences'], elapsed_match=cut['exact_elapsed'],
                        final_ns=delta['virtual_ns'], final_instructions=delta['instruction_count'],
                        peak_ns=cut['max_delta_ns'], peak_instructions=cut['max_delta_instructions'])


def _audio(api, facts):
    rows = facts['dma_and_drain']
    api._check({(r['rate'], r['channels']) for r in rows if r['dma']} ==
               {(rate, channels) for rate in (8000, 32000) for channels in (1, 2)}
               and any(r['phase'] == 'aux' and r['timer'] for r in rows)
               and any(r['phase'] == 'drain' and not r['dma'] for r in rows)
               and all(r['epochs'] == 3 and r['final_bytes'] >= r['initial_bytes'] for r in rows)
               and facts['ring']['verified_restores'] == 4, 'incomplete SB16 recovery')
    api._check({r['capture'] for r in facts['mixer']} == {'legacy-default', 's16-stereo'}
               and all(r['routes'] == 4 and r['dropped'] == 0 for r in facts['mixer']),
               'incomplete OPL recovery')


def _games(api, review):
    facts, inputs = review['observations'], review['inputs']
    mouse, result = facts['mouse'], facts['exit']
    api._check(mouse['ammo'] == '50,50,49,49' and mouse['neutral_mouse_after_release'] == 'True'
               and mouse['shot_ns'] == mouse['control_ns'] == mouse['released_ns']
               and mouse['guest_exit'] == '0' and mouse['driver_sha256'] == inputs['driver'],
               'incomplete mouse comparison')
    api._check(result['ammo'] == [50, 49] and result['shot']['dropped_frames'] == 0
               and result['shot']['correlation']['score'] > result['control']['score']
               and result['owner_alive_on_return'] and result['normal'] and result['code'] == 0,
               'incomplete keyboard and audio comparison')
    for save in facts['saves']:
        api._check(save['historical_save_sha256'] == inputs['game_save_' + save['save_origin']]
                   and save['game_save_loaded_ammo'] == '50', 'different save')
    tones = facts['tone']
    api._check(tones['alias']['image'] == inputs['layers']
               and tones['cases']['S-legacy-default']['stereo_loss'] is True
               and tones['cases']['S-s16-stereo']['stereo_loss'] is False,
               'changed stereo comparison')


def _sources(api, review, root):
    api._current(api.module_digest(review['modules'], root) == review['modules_sha256'],
                 'changed campaign implementation')
    package = root / api.ROOTS['fdisbull'] / 'fdisbull' if root else Path(find_spec('fdisbull').origin).parent
    for path, expected in review['native_inputs'].items():
        api._current(api._file(package, path.removeprefix('src/fdisbull/')) == expected, 'changed ' + path)
    if root is not None:
        for path, expected in review['test_hashes'].items():
            api._current(api._file(root, path) == expected, 'changed ' + path)


def check_combined(api, inventory, verified, name, *, root=None, declaration=None, plan=None):
    """Check both the independent decision and the live state of all its inputs."""
    try:
        scope, accepted = COMBINED_REVIEWS[name]
        item = _item(inventory, name)
        review = item['review']
        api._check(item['qualification'] == 'qualified' and review['format'] == 'fdisbull-dos-campaign-review-1'
                   and review['scope'] == scope and review['decision'] == 'qualified' and review['independent'] is True,
                   'missing combined decision')
        submitted = {key: value for key, value in review.items()
                     if key not in ('decision', 'independent', 'observations_sha256')}
        api._check(api.digest(submitted) == review['observations_sha256'], 'different submitted observations')
        # Verify the independent decision before using any path in the record.
        api._check(api.digest(review) == accepted, 'changed independent campaign decision')
        if plan is not None:
            api._check(declaration['review_sha256'] == accepted and declaration['id'] == name
                       and declaration['qualification'] == 'qualified', 'different plan review')
            api._current(api.campaign_selection(plan, declaration) == review['selection_sha256'],
                         'changed campaign selections, inputs or acceptance criteria')
        linked = _linked_selections(api, inventory, verified, review, root, plan)
        direct = _direct_selections(api, name, review, plan)
        if plan is not None:
            chosen = declaration['existing_test_sets']
            api._check(len(chosen) == len(linked) + len(direct) == len(set(chosen))
                       and set(chosen) == linked | direct, 'incomplete combined selection')
        _restores(api, review)
        if name == COLD:
            _audio(api, review['observations']['audio'])
        else:
            _games(api, review)
        _sources(api, review, root)
    except api.StaleReview as error:
        return 'stale', str(error)
    except (AttributeError, ImportError, KeyError, OSError, OverflowError, TypeError, ValueError) as error:
        return 'invalid', str(error)
    return 'current', None


def check_programs(api, inventory, verified, *, declaration=None, plan=None, root=None):
    """A process and TSR decision needs every original comparison, including both return routes."""
    name = api.PROGRAMS
    try:
        item = _item(inventory, name)
        decision = item['review']
        api._check(item['qualification'] == 'qualified'
                   and decision['format'] == 'fdisbull-dos-program-review-1'
                   and decision['scope'] == 'selected-dos-programs-tsr-and-driver'
                   and decision['decision'] == 'qualified' and decision['independent'] is True
                   and decision['note'].strip() and decision['differences'].strip()
                   and api.digest(decision) == api.DECISIONS.get(name), 'missing independent program decision')
        api._current(api._decisions() == api.DECISIONS and (root is None or api._decisions(root) == api.DECISIONS),
                     'changed program decision registry')
        original = {k: v for k, v in decision.items() if k not in ('decision', 'independent', 'observations_sha256')}
        api._check(api.digest(original) == decision['observations_sha256'], 'different program observations')
        selected = _linked_selections(api, inventory, verified, decision, root, plan)
        api._check(len(selected) == 18
                   and {'checkpoint-child-paired', 'checkpoint-tsr-paired', 'tsr-parent-return-paired',
                        'public-call-paired', 'debug-stop-native'} <= selected,
                   'incomplete program comparisons')
        if plan is not None:
            api._check(declaration['review_sha256'] == api.DECISIONS[name]
                       and selected == set(declaration['existing_test_sets'])
                       and len(selected) == len(declaration['existing_test_sets']), 'incomplete program selection')
            api._current(api.campaign_selection(plan, declaration) == decision['selection_sha256'],
                         'changed program inputs or acceptance criteria')
    except api.StaleReview as error:
        return 'stale', str(error)
    except (AttributeError, ImportError, KeyError, OSError, OverflowError, TypeError, ValueError) as error:
        return 'invalid', str(error)
    return 'current', None
