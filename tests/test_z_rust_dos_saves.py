"""Offline Z save inspection on one paused Rust-DOS guest."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError
from fdisbull.z_capture import save_recipe, validate_recipe
from fdisbull.z_controller import ZController
from test_rust_dos_transfer import _paged_probe
from test_serializer_discovery import BASE, fixture as save_image
from test_z_controller import FakeProject, SOURCE


IMAGE, CODE = save_image()
IMAGE = IMAGE.ljust(0x11000, b'\0')
CODE_RANGE = [[BASE, BASE + len(CODE)]]
DISCOVERY = 'serializer-discovery'
CANDIDATES = 'serializer-candidates'
OPTIONS = {
    DISCOVERY: dict(ranges=[[BASE, BASE + len(IMAGE)]], code_ranges=CODE_RANGE,
                    filenames=['actors.dat', 'worlds.dat']),
    CANDIDATES: dict(ranges=CODE_RANGE, serializers=[dict(entry=BASE + 0x2000,
                     operation='write', filename='eax', buffer='edx', length='ebx')]),
}


class SaveProbe(RustDOSProbe):
    def __init__(self, directory):
        super().__init__(sys.executable, directory, deterministic=True)
        cpu = _paged_probe('protected')
        self.raw = dict(cpu.raw, cr0='00000011')  # Flat, unpaged RAM.
        self.current = dict(cpu.initial, memory={'mb': 8}, quiescent=True, op=None, input_queue=0,
                            instance='0123456789abcdef', activity=dict(emulated_ns=1234567, frames_drawn=1))
        self.requests = []
        self.reads = []
        self.damage_index = 2
        self.damage = {}
        self.change = {}

    def _json_request(self, method, path, *, timeout, if_state_seq=None):
        self.requests.append(path)
        if method != 'GET':
            pytest.fail(f'Unexpected {method} during inspection')
        if path == '/api/status':
            return deepcopy(self.current)
        if path == '/api/registers':
            return deepcopy(self.raw)
        if if_state_seq != 7:
            pytest.fail('Every RAM and A20 read must use the observed state sequence')
        identity = dict(state_seq=7, stop_seq=5)
        if path == '/api/xms':
            return dict(identity, a20=True)
        match = re.fullmatch(r'/api/memory\?addr=lin:0x([0-9A-F]+)&len=(\d+)&format=base64', path)
        if not match:
            pytest.fail(f'Unexpected read {path}')
        address, size = int(match[1], 16), int(match[2])
        self.reads.append((address, size))
        offset = address - BASE
        if not 0 <= offset < offset + size <= len(IMAGE):
            pytest.fail('Out-of-range speculative read reached the guest')
        data = IMAGE[offset:offset + size]
        reply = dict(identity, addr=f'{address:05X}', len=size, base64=base64.b64encode(data).decode())
        self.current.update(self.change)
        if len(self.reads) == self.damage_index:
            if self.damage is None:
                raise RustDOSProbeError('Read refused')
            reply.update(self.damage)
        return reply


@pytest.fixture
def inspection(tmp_path):
    actions = tmp_path / 'actions.py'
    actions.write_text(SOURCE)
    session = RustDOSSession.__new__(RustDOSSession)
    session.run_id = 'a' * 32
    session.deterministic = True
    session.closed = False
    session.probe = SaveProbe(tmp_path)
    session.memory = lambda *a, **kw: pytest.fail('Unbound session memory read')
    with ZController(FakeProject(), session, actions) as controller:
        yield controller, session.probe
        session.closed = True  # No emulator or project history to tear down.


def test_lists_save_inspection_without_contacting_guest(inspection):
    controller, probe = inspection
    listing = controller.handle({'verb': 'list'})['result']
    for verb in OPTIONS:
        assert verb in listing['builtins'] and verb in listing['builtin_parameters']
        assert verb not in listing['unavailable_builtins']
    assert 'call' in listing['unavailable_builtins']
    assert not probe.requests


@pytest.mark.parametrize('verb', OPTIONS)
def test_guarded_reads_retain_raw_evidence_and_return_summary(inspection, tmp_path, verb):
    controller, probe = inspection
    reply = controller.handle({'verb': verb, 'params': OPTIONS[verb]})
    assert reply['ok'], reply
    summary = reply['result']
    path = Path(summary['path'])
    assert path.parent == tmp_path / 'evidence'
    raw = json.loads(path.read_text())
    assert raw == controller.ctx.state[verb.replace('-', '_')]
    assert not raw['issues']
    assert probe.requests[-1] == '/api/status'
    if verb == DISCOVERY:
        assert probe.reads == [(BASE, 65536), (BASE + 65536, 4096)]
        assert 'calls' not in summary and summary['call_count'] == len(raw['calls']) == 2
        assert summary['serializer_targets'][0]['entry'] == BASE + 0x2000
    else:
        assert probe.reads == [(BASE, len(CODE)), (BASE + 0x4000, 256), (BASE + 0x4040, 256)]
        assert 'candidates' not in summary and summary['candidate_count'] == 2
        assert {(c['filename']['text'], c['length']) for c in raw['candidates']} == {
            ('actors.dat', 68), ('worlds.dat', 148)}


def assert_preserved(controller, verb):
    key = verb.replace('-', '_')
    controller.ctx.state[key] = {'previous': True}
    before = deepcopy(controller.ctx.state)
    path = controller.ctx.root / 'previous.json'
    path.write_bytes(b'{"previous": true}\n')
    result = controller.handle({'verb': verb, 'params': dict(OPTIONS[verb], output=path.name)})
    assert result['ok'] is False and 'result' not in result
    assert controller.ctx.state == before
    assert path.read_bytes() == b'{"previous": true}\n'


@pytest.mark.parametrize('verb', OPTIONS)
def test_failed_initial_code_read_cannot_publish_an_empty_result(inspection, verb):
    controller, probe = inspection
    probe.damage_index = 1
    probe.damage = None
    assert_preserved(controller, verb)
    assert probe.reads


@pytest.mark.parametrize('verb', OPTIONS)
@pytest.mark.parametrize('damage', [None, {'state_seq': 8}, {'stop_seq': 6}, {'addr': '00000'},
                                    {'len': True}, {'base64': '!!'}, {'base64': 'AA=='}])
def test_caught_literal_or_second_chunk_failure_invalidates_analysis(inspection, verb, damage):
    controller, probe = inspection
    probe.damage = damage
    assert_preserved(controller, verb)
    assert len(probe.reads) >= 2


@pytest.mark.parametrize('change', [
    {'instance': 'fedcba9876543210'}, {'program': 'OTHER.EXE'}, {'state_seq': 8},
    {'paused': False}, {'quiescent': False}, {'icount': 2},
])
def test_changed_guest_after_successful_read_prevents_publication(inspection, change):
    controller, probe = inspection
    probe.change = change
    assert_preserved(controller, CANDIDATES)
    assert probe.reads


@pytest.mark.parametrize('invalid', [
    {'input_queue': 1}, {'input_queue': False}, {'instance': ''}, {'program': ''}, {'paused': False}, {'quiescent': False}, {'op': 1},
])
def test_requires_an_identified_idle_pause_before_memory_reads(inspection, invalid):
    controller, probe = inspection
    probe.current.update(invalid)
    assert_preserved(controller, DISCOVERY)
    assert not probe.reads


@pytest.mark.parametrize('verb,invalid', [
    (DISCOVERY, {'summary': 1}), (DISCOVERY, {'output': None}),
    (DISCOVERY, {'output': 'bad\x00name'}), (DISCOVERY, {'unknown': 1}),
    (DISCOVERY, {'ranges': []}), (DISCOVERY, {'code_ranges': []}),
    (DISCOVERY, {'code_ranges': [[0, 1]]}), (DISCOVERY, {'file_sizes': {'a': False}}),
    (DISCOVERY, {'max_bytes': 1}), (DISCOVERY, {'filenames': 'actors.dat'}),
    (CANDIDATES, {'output': False}), (CANDIDATES, {'read_bytes': 7}),
    (CANDIDATES, {'max_instructions': 0}), (CANDIDATES, {'ranges': [[1, 65538]]}),
    (CANDIDATES, {'serializers': [{'entry': 1}]}), (CANDIDATES, {'address_space': 'physical'}),
])
def test_invalid_inspection_blocks_earlier_steps_and_keeps_work_pending(inspection, tmp_path, verb, invalid):
    owner, probe = inspection
    params = {**OPTIONS[verb], **invalid}
    bad = {'verb': verb, 'params': params}
    # A saved route or queue can originate in a different session.
    for name, steps in [('old', [bad]), ('outer', [{'verb': 'step'}, {'verb': 'old'}])]:
        save_recipe(owner.recipes_path, name, validate_recipe(name, steps))
    owner.ctx.work_queue('add', id='pending', operation=bad)
    original = (tmp_path / 'work.z.json').read_bytes()
    saved = owner.recipes_path.read_bytes()
    listing = owner.handle({'verb': 'list'})['result']
    assert set(listing['unavailable_actions']) == {'old', 'outer'}
    for request in (bad, {'verb': 'outer'}, {'verb': 'run-work'},
                    {'verb': 'run-work', 'params': {'id': 'pending'}},
                    {'verb': 'capture-action', 'params': {'name': 'new', 'steps': [bad], 'execute': True}}):
        reply = owner.handle(request)
        assert not reply['ok'], reply
        assert 'count' not in owner.ctx.state and not probe.requests
        assert (tmp_path / 'work.z.json').read_bytes() == original and owner.recipes_path.read_bytes() == saved
        assert not (tmp_path / 'evidence').exists()


@pytest.mark.parametrize('verb', OPTIONS)
def test_valid_inspection_works_in_a_recipe_and_a_queue(inspection, verb):
    owner, probe = inspection
    step = {'verb': verb, 'params': OPTIONS[verb]}
    reply = owner.handle({'verb': 'capture-action', 'params': {'name': 'inspect', 'steps': [step]}})
    assert reply['ok'] and not probe.requests
    owner.ctx.work_queue('add', id='pending', operation={'verb': 'inspect'})
    reply = owner.handle({'verb': 'run-work', 'params': {'id': 'pending'}})
    assert reply['ok'], reply
    assert probe.reads and owner.ctx.state[verb.replace('-', '_')]['issues'] == []


def test_python_and_json_evidence_defaults_on_rust_dos(inspection, tmp_path):
    owner, probe = inspection
    raw = owner.ctx.serializer_candidates(**OPTIONS[CANDIDATES])
    assert raw is owner.ctx.state['serializer_candidates']
    assert 'path' not in raw and not (tmp_path / 'evidence').exists()
    first = owner.handle(dict(verb=CANDIDATES, params=dict(OPTIONS[CANDIDATES], summary=False)))['result']
    path = Path(first.pop('path'))
    second = owner.handle(dict(verb=CANDIDATES, params=OPTIONS[CANDIDATES]))['result']
    assert first == raw == json.loads(path.read_text()) and path != Path(second['path'])
    reply = owner.ctx.serializer_discovery(**OPTIONS[DISCOVERY], summary=False)
    assert Path(reply.pop('path')) == tmp_path / 'evidence' / 'serializer-discovery.json'
    assert reply == owner.ctx.state['serializer_discovery']


@pytest.mark.parametrize('clock', [False, True])
def test_read_capabilities_are_independent_of_the_guest_timer(inspection, clock):
    owner, probe = inspection
    owner.ctx.d.deterministic = clock
    listing = owner.handle({'verb': 'list'})['result']
    assert 'read_bytes' not in json.dumps(listing['builtin_parameters'][DISCOVERY])
    assert 'read_bytes' not in json.dumps(listing['builtin_parameters'][CANDIDATES])
    raw = {'call', 'invoke-native', 'capture-native-call', 'invoke-captured-call', 'native-capture-watch'}
    assert set(listing['unavailable_builtins']) == (raw if clock else raw | {'sample-contexts'})
    assert not probe.requests


@pytest.mark.parametrize('failure', ['a20', 'ram', 'guest_ns', 'owner', 'probe', 'reply', 'timeout'])
def test_context_drift_and_transport_failures_cannot_be_downgraded_to_issues(inspection, failure):
    owner, probe = inspection
    original = probe._json_request

    def read(method, path, **kwargs):
        reply = original(method, path, **kwargs)
        if path.startswith('/api/memory') and len(probe.reads) == 1:
            if failure == 'ram':
                probe.current['memory']['mb'] += 1
            elif failure == 'guest_ns':
                probe.current['activity']['emulated_ns'] += 1
            elif failure == 'owner':
                owner.ctx.d.run_id = 'b' * 32
            elif failure == 'probe':
                owner.ctx.d.probe = SaveProbe(owner.ctx.root)
            elif failure == 'reply':
                raise ValueError('Malformed response')
            elif failure == 'timeout':
                raise TimeoutError('Transport deadline')
        if path == '/api/xms' and probe.reads and failure == 'a20':
            reply['a20'] = False
        return reply

    probe._json_request = read
    assert_preserved(owner, DISCOVERY)
    assert len(probe.reads) == (1 if failure in ('owner', 'probe', 'reply', 'timeout') else 2)
    if failure == 'probe':
        assert not owner.ctx.d.probe.requests


def test_nested_inspection_respects_shorter_deadline(inspection):
    import time
    owner, probe = inspection
    deadline = time.monotonic() + 30
    original = probe._json_request

    def read(*args, **kwargs):
        assert probe._request_deadline == deadline
        return original(*args, **kwargs)

    probe._json_request = read
    with probe.request_budget(deadline):
        assert owner.handle(dict(verb=DISCOVERY, params=OPTIONS[DISCOVERY]))['ok']
        assert probe._request_deadline == deadline
    assert probe._request_deadline is None


def test_paged_discovery_checks_two_noncontiguous_frames_at_one_stop(inspection):
    from test_rust_dos_protected_ram import _pages

    owner, probe = inspection
    pages, _, memory, calls = _pages()
    original = probe._json_request
    probe.raw['cr0'] = '80000011'

    def read(method, path, **kwargs):
        if path.startswith('/api/memory'):
            return pages.probe._json_request(method, path, **kwargs)
        return original(method, path, **kwargs)

    probe._json_request = read
    request = dict(verb=DISCOVERY, params=dict(ranges=[[0xffe, 0x1002]]))
    reply = owner.handle(request)
    assert reply['ok'] and not reply['result']['issues']
    assert calls[-3:] == [('phy', 0x6ffe, 2), ('phy', 0x8000, 2), ('lin', 0xffe, 4)]
    old = owner.ctx.state['serializer_discovery']
    path = Path(reply['result']['path'])
    content = path.read_bytes()
    memory[0x8001] ^= 1
    assert not owner.handle(request)['ok']
    assert owner.ctx.state['serializer_discovery'] is old and path.read_bytes() == content


def test_reader_cannot_escape_or_outlive_its_deadline(inspection):
    import time
    owner, probe = inspection
    with owner.ctx.d._serializer_reader() as read:
        assert read(BASE, 2) == CODE[:2]
    before = probe.requests.copy()
    with pytest.raises(RustDOSProbeError):
        read(BASE, 2)
    with probe.request_budget(time.monotonic() - 1):
        assert_preserved(owner, DISCOVERY)
    assert probe.requests == before


def test_missing_operation_identity_blocks_read(inspection):
    owner, probe = inspection
    del probe.current['op']
    assert_preserved(owner, DISCOVERY)
    assert probe.requests == ['/api/status']


@pytest.mark.parametrize('verb', OPTIONS)
def test_failed_file_replacement_keeps_both_previous_results(inspection, monkeypatch, verb):
    owner, probe = inspection
    before = set(owner.ctx.root.iterdir())

    def full(self, destination):
        assert self.parent == destination.parent == owner.ctx.root
        assert json.loads(self.read_text())['address_space'] == 'linear32'
        raise OSError('Cannot replace report')

    monkeypatch.setattr(Path, 'replace', full)
    assert_preserved(owner, verb)
    assert set(owner.ctx.root.iterdir()) == before | {owner.ctx.root / 'previous.json'}
    assert probe.reads


def test_existing_directory_is_rejected_before_inspection(inspection, tmp_path):
    owner, probe = inspection
    sub = tmp_path / 'output'
    sub.mkdir()
    reply = owner.handle(dict(verb=DISCOVERY, params=dict(OPTIONS[DISCOVERY], output='output')))
    assert not reply['ok'] and not probe.requests and not owner.ctx.state
