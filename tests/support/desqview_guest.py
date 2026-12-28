"""Bounded physical keyboard and observation helpers for one private DESQview layout."""
from hashlib import sha256
from pathlib import Path
import os
import json

from fdisbull.desqview_runtime import prepare_profile
from fdisbull.qemm_runtime import _FATVolume


MEMBER = r'\DV\MS.COM'
MEMBER_SHA256 = 'b2f498f1148bb980856025bd1900e788d5bb23e91eeaeb3ee78ae4a7f03bbd1f'


def machine(project, image):
    profile = prepare_profile(image, qemm=True, qemm_config_name='DCONFIG.SYS', startup=r'\DAUTO.BAT',
                              modules=[r'\DV\DV.COM', MEMBER, r'\DV\DESQVIEW.DIR', r'\DV\DESQVIEW.DVO'])
    assert profile['boot_image']['sha256'] == os.environ['FDISBULL_DESQVIEW_IMAGE_SHA256']
    return project.machine(os.environ['FDISBULL_QEMU_DOS'], boot_image=image,
                           guest_profile=profile, transport='pipe',
                           firmware=os.environ['FDISBULL_QEMU_DOS_FIRMWARE'],
                           checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])


def program(image):
    member = _FATVolume(Path(image).read_bytes()).read(MEMBER, maximum=65536)
    assert len(member) == 734 and sha256(member).hexdigest() == MEMBER_SHA256
    return member


def run(debug, ms):
    outcome = debug.run(timeout_ms=ms)
    assert outcome['outcome'] in ('tracking-budget', 'timeout'), outcome['outcome']
    assert not debug.tracking_status()['fenced']
    return outcome


def _deliver(debug, count, *, release=False, menu_lease=None):
    """Wait for the current batch without ever submitting another copy."""
    # The first run includes the QMP status check and input acknowledgement.
    # Give the release more of its 1,520 ms here. A longer key-down interval
    # could trigger auto-repeat. A transport timeout still ends the attempt.
    intervals = (540,) + (140,) * 7 if release else (190,) * 8
    accepted = False
    for ms in intervals:
        result = run(debug, ms)
        state = debug.input_state()
        assert state['valid']
        if menu_lease is not None:
            assert set(state['leases']) == {menu_lease}
        if not state['pending_edges']:
            receipt = state['last_delivery']
            assert receipt['delivery'] == 'qmp_accepted' and receipt['edge_count'] == count
            if menu_lease is not None:
                # A tracking stop in the dispatch window can coincide with Alt.
                # A new stop on a later run proves the guest advanced with Alt
                # held. Only the menu check in keys() proves a visible response.
                prior_acceptance = accepted
                accepted = True
                reason = result.get('session', {}).get('stop_reason', {})
                if reason.get('origin') == 'deadline-before-dispatch':
                    continue
                if result['outcome'] == 'tracking-budget':
                    stops = result.get('internal_tracking_stops', 0)
                    if not prior_acceptance or type(stops) is not int or stops <= 0:
                        continue
            return state
    if menu_lease is not None:
        raise TimeoutError('No guest progress with Alt held before the menu deadline')
    raise TimeoutError('Keyboard edges still pending')


def tap(debug, *chord):
    # DESQview can miss an Alt tap if both edges arrive in a single batch.
    # Keep the down and up intervals separate, including for shifted text.
    held = [debug.keyboard_key_down(key)['lease'] for key in chord]
    _deliver(debug, len(held), menu_lease=held[0] if chord == ('alt',) else None)
    for lease in reversed(held):
        debug.keyboard_key_up(lease)
    assert not _deliver(debug, len(held), release=True)['leases']


def keys(debug, *names):
    for key in names:
        tap(debug, key)
        run(debug, 450)
        if key == 'alt':
            screen(debug, 'Open Window', 'Switch Windows')


def read(debug, addr, length, space='virtual'):
    data = bytes.fromhex(debug.memory(addr, length=length, space=space)['hex'])
    assert len(data) == length
    return data


def screen(debug, *needles):
    """Keep screen contents private. Never resend an input while awaiting the UI."""
    for attempt in range(11):
        if attempt:
            run(debug, 350)
        text = read(debug, 0xb8000, 4000, 'physical')[::2].decode('cp437')
        if all(term in text for term in needles):
            return
    raise AssertionError(f'Missing DESQview screen predicates {needles}')


def seek(debug, member, *, expected_base=None, exclude=None):
    # Candidate matches only select possible execution stops. The automatic
    # tracker must independently identify the running task and its source.
    if expected_base is None:
        for _ in range(12):
            ram = b''.join(read(debug, a, 65536) for a in range(0, 0xa0000, 65536))
            matches = [a for a in range(0, len(ram), 16) if a != exclude and ram.startswith(member[:32], a)]
            if matches:
                break
            # Observe another scheduler interval. Never send the open command twice.
            run(debug, 170)
    else:
        # Both copies continue to execute in the background. A highlighted
        # title bar alone does not identify which copy reaches the CPU next.
        matches = [expected_base]
    assert 1 <= len(matches) <= 16
    points = {}
    try:
        for address in matches:
            points[debug.breakpoint(address + 90)['breakpoint_id']] = address
        for _ in range(5):
            stop = debug.run(timeout_ms=2500)
            if stop['outcome'] == 'breakpoint':
                ids = stop['session']['stop_reason']['breakpoint_ids']
                mine = set(ids).intersection(points)
                assert len(mine) == 1
                return points[mine.pop()]
            assert stop['outcome'] in ('tracking-budget', 'timeout')
        raise TimeoutError('No observed MS.COM program boundary')
    finally:
        for identifier in points:
            debug.delete_breakpoint(identifier)


def observe(project, debug, member, base):
    """Cross-check the MS.COM monitor at its known execution boundary."""
    return observe_program(project, debug, member, base, path=MEMBER, pin=MEMBER_SHA256,
                           stop_offset=90, ranges=3, verified_bytes=364)


def observe_program(project, debug, member, base, *, path, pin, stop_offset, ranges, verified_bytes):
    """Require a live task, physical readbacks and execution in a matching range."""
    assert sha256(member).hexdigest() == pin
    status = debug.tracking_status()
    assert status['state'] == 'qualified-stopped-bindings' and not status['fenced']
    source, = [s for s in status['sources'] if s['source']['path'] == path]
    assert source['source']['carrier_sha256'] == pin
    identity = source['identity']
    assert identity['provider'] == 'source-qualified-desqview'
    native = identity['native']
    relation = native['process_membership']
    assert relation['qualified'] and relation['task_handle'] == native['handle']
    assert relation['owner_process_record'] == native['process_identity']['record']
    assert relation['owner_mapping_context'] == native['process_identity']['mapping_context']
    task = source['task']
    view = project.runtime_mappings(task)
    assert not view['truncated'] and view['task']['ended'] is None
    assert len(view['bindings']) == ranges
    assert set(source['bindings']) == {b['id'] for b in view['bindings']}
    assert source['physical_qualification']['qualified']
    window = read(debug, base, len(member))
    assert int(debug.registers()['linear_pc'], 16) == base + stop_offset
    covered = set()
    for b in view['bindings']:
        first = b['linear_start'] - base
        last = first + b['length']
        assert 0 <= first < last <= len(member)
        assert b['physical_qualification']['qualified']
        assert b['physical_qualification']['passes'] == 2
        assert window[first:last] == member[first:last] == read(debug, b['physical_start'], b['length'], 'physical')
        covered.update(range(first, last))
    assert len(covered) == verified_bytes and stop_offset in covered
    assert debug.tracking_status() == status
    return dict(task=task, handle=native['handle'], epoch=view['task']['capture_epoch'],
                process=native['process_identity']['key'], episode=identity['process_episode']['incarnation'],
                generation=identity['generation'], created=identity['creation_observed'],
                process_generation=identity['process_episode']['generation'],
                process_created=identity['process_episode']['creation_observed'],
                bindings=view['bindings'], window=window, base=base)


def events(project, run):
    rows = project.db.execute("SELECT data,sha256 FROM debug_artifacts "
                              "WHERE run=? AND kind='runtime-tracking' ORDER BY rowid", (run,))
    result = []
    for raw, expected in rows:
        assert sha256(raw).hexdigest() == expected
        event = json.loads(raw)
        doc = event['document']
        if event['kind'] == 'native-lifecycle' and doc['kind'] in ('create', 'end', 'free', 'process-create', 'process-end'):
            assert doc['containment_qualified']
            result.append((doc['kind'], doc['handle'], doc['process_identity']['key']))
        if event['kind'] == 'observation-error':
            assert doc['phase'] == 'source-discovery'
            assert doc['error']['type'] == 'SourceMatchError'
            assert doc['lifetime_action'] == 'preserved-native-provider'
    return result
