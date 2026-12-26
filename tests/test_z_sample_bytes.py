"""Read a numeric EIP hypothesis at an existing protected-mode pause."""
from copy import deepcopy

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.z_rust_samples import sample_contexts
from test_z_rust_dos_saves import BASE, IMAGE, SaveProbe


class BreakpointProbe(SaveProbe):
    def __init__(self, directory, address=BASE):
        super().__init__(directory)
        # The sampler needs an unedited journal pause, unlike save inspection.
        self.raw.update(stop_seq=7, eip=f'{address:08X}', ip=f'{address & 0xffff:04X}')
        pc = f'0008:{address:0{8 if address > 0xffff else 4}X}'
        self.current.update(stop_seq=7, cs_ip=pc, stop=dict(
            type='paused', reason='breakpoint', breakpoint=pc, cs_ip=pc, seq=7, op=3, cause=3,
            emu_ns=self.current['activity']['emulated_ns'], icount=self.current['icount'],
            registers=deepcopy(self.raw)))
        self.damage_index = 1

    def _json_request(self, method, path, **options):
        reply = super()._json_request(method, path, **options)
        if reply.get('stop_seq') == 5:
            reply['stop_seq'] = 7
        return reply


def paused_session(tmp_path, address=BASE):
    session = RustDOSSession.__new__(RustDOSSession)
    session.closed = False
    session.deterministic = True
    session.run_id = 'a' * 32
    session.probe = BreakpointProbe(tmp_path, address)
    session.status = lambda: dict(session.probe.status(), run=session.run_id, backend='rust-dos',
                                  live=True, state='paused')
    session._run_deterministic = lambda **kw: pytest.fail('Resumed a breakpoint')
    session.memory = lambda *a, **kw: pytest.fail('Read without a bound snapshot')
    return session


def sample_pause(session, *, failed=False):
    result = sample_contexts(session, linear_bytes=12)
    assert result['status'] == 'stopped' and result['completed_probes'] == 0, result
    row, = result['observations']
    assert row['stop']['kind'] == 'breakpoint' and row['cpu_mode'] == 'protected'
    if failed:
        assert result['selector_candidates'] == []
        assert result['errors'] and result['errors'][0]['phase']
        probe = row.get('linear_ip_probe', {})
        assert probe.get('status') != 'observed_bytes' and 'hex' not in probe
    else:
        assert not result['errors']
        candidate, = result['selector_candidates']
        assert candidate['selector'] == '0x8' and candidate['qualified'] is False
        assert candidate['observation_indices'] == [0] and candidate['observed_ips'] == [hex(int(row['ip'], 16))]
    return row


def test_existing_breakpoint_allows_one_unqualified_numeric_eip_read(tmp_path):
    session = paused_session(tmp_path)
    row = sample_pause(session)
    probe = row['linear_ip_probe']
    assert int(row['ip'], 16) == BASE
    assert probe['address'] == hex(BASE) and probe['requested_bytes'] == 12
    assert 'unqualified' in probe['mapping']
    assert probe['status'] == 'observed_bytes' and probe['hex'] == IMAGE[:12].hex()
    assert session.probe.reads == [(BASE, 12)]


@pytest.mark.parametrize('address', [0x100, 0x9fffc, 0xa0000, 0x800000])
def test_unqualified_span_is_unresolved_without_a_transport_read(tmp_path, address):
    session = paused_session(tmp_path, address)
    probe = sample_pause(session)['linear_ip_probe']
    assert probe['status'] == 'unresolved' and 'hex' not in probe
    assert not session.probe.reads


def test_matching_low_word_does_not_bind_a_different_journal_eip(tmp_path):
    session = paused_session(tmp_path)
    other = f'{BASE + 0x10000:08X}'
    session.probe.current['stop']['registers']['eip'] = other
    result = sample_contexts(session, linear_bytes=12)
    assert result['errors'][0]['phase'] == 'registers'
    assert result['observations'] == result['selector_candidates'] == []
    assert not session.probe.reads


@pytest.mark.parametrize('damage', [None, {'state_seq': 8}, {'stop_seq': 6}, {'addr': '00000'},
                                    {'base64': '!!'}, {'base64': 'AA=='}])
def test_read_failure_keeps_the_register_row_only(tmp_path, damage):
    session = paused_session(tmp_path)
    session.probe.damage = damage
    sample_pause(session, failed=True)
    assert session.probe.reads == [(BASE, 12)]


@pytest.mark.parametrize('change', ['run', 'probe', 'instance', 'icount', 'ram'])
def test_changed_owner_or_pause_before_ram_acquisition(tmp_path, change):
    session = paused_session(tmp_path)
    original, status = session.probe, session.status

    def capture_then_change():
        pause = status()
        if change == 'run':
            session.run_id = 'b' * 32
        elif change == 'probe':
            session.probe = BreakpointProbe(tmp_path)
        elif change == 'instance':
            original.current['instance'] = 'fedcba9876543210'
        elif change == 'ram':
            original.current['memory']['mb'] += 1
        else:
            original.current['icount'] += 1
            original.current['stop']['icount'] += 1
        return pause

    session.status = capture_then_change
    if change == 'run':
        result = sample_contexts(session, linear_bytes=12)
        assert result['status'] == 'error' and result['errors'][0]['phase']
        assert result['observations'] == result['selector_candidates'] == []
    else:
        sample_pause(session, failed=True)
    assert not original.reads and not session.probe.reads


def test_status_change_after_read_discards_the_bytes(tmp_path):
    session = paused_session(tmp_path)
    session.probe.change = {'instance': 'fedcba9876543210'}
    sample_pause(session, failed=True)
    assert session.probe.reads == [(BASE, 12)]


@pytest.mark.parametrize('size', [True, False, -1, 65, 1.5, '32', None])
def test_bad_byte_request_does_not_contact_the_debugger(tmp_path, size):
    session = paused_session(tmp_path)
    with pytest.raises(ValueError, match='linear_bytes'):
        sample_contexts(session, linear_bytes=size)
    assert not session.probe.requests


def test_save_and_probe_sequence_rules_differ(tmp_path):
    session = paused_session(tmp_path)
    session.probe.current['state_seq'] += 1
    reply = sample_contexts(session, linear_bytes=1)
    assert reply['status'] == 'error' and not reply['observations']
    assert not session.probe.reads


@pytest.mark.parametrize('ordinary', [False, True])
def test_zero_bytes_never_opens_a_reader(monkeypatch, ordinary):
    from test_z_rust_dos_contexts import Session, Ordinary
    session = Ordinary() if ordinary else Session()
    if not ordinary:
        session.queue()
    monkeypatch.setattr('fdisbull.rust_dos_ram.paused_linear_reader',
                        lambda *a, **kw: pytest.fail('Opened a reader for a register-only sample'))
    result = sample_contexts(session, probes=1, linear_bytes=0)
    assert result['status'] == 'sampled' and not result['errors']
    assert all('linear_ip_probe' not in row for row in result['observations'])


@pytest.mark.parametrize('ordinary', [False, True])
@pytest.mark.parametrize('interrupt', ['read', 'after', 'deadline', 'breakpoint', 'exit'])
def test_owner_stop_and_read_failures_prevent_next_interval(monkeypatch, ordinary, interrupt):
    from contextlib import contextmanager
    from fdisbull.rust_dos_probe import RustDOSProbeError
    from test_z_rust_dos_contexts import Session, Ordinary

    if ordinary:
        reason = {'breakpoint': 'breakpoint', 'exit': 'program_exit'}.get(interrupt, 'sample_time')
        owner = Ordinary(reason=reason)
    else:
        owner = Session()
        if interrupt == 'exit':
            owner.queue('program_exit', 'guest_exit')
        elif interrupt == 'breakpoint':
            owner.queue('breakpoint', 'breakpoint')
        else:
            owner.queue()
    visits = []

    @contextmanager
    def reader(session, *, expected):
        assert session is owner and session.probe._request_deadline is not None
        visits.append(expected['state_seq'])

        def read(address, length):
            assert length == 1 and address == int(expected['stop']['registers']['ip'], 16)
            if len(visits) == 2 and interrupt == 'read':
                raise RustDOSProbeError('Changed state during read')
            return b'X'

        yield read
        if len(visits) == 2:
            if interrupt == 'after':
                raise RustDOSProbeError('Lost the reported pause')
            if interrupt == 'deadline':
                raise TimeoutError('Expired while confirming the current pause')

    monkeypatch.setattr('fdisbull.rust_dos_ram.paused_linear_reader', reader)
    result = sample_contexts(owner, probes=2, linear_bytes=1)
    assert result['completed_probes'] == len(owner.advances) == 1
    assert visits == ([5] if interrupt == 'exit' else [5, 8])
    rows = result['observations']
    assert rows[0]['linear_ip_probe']['hex'] == '58'
    if interrupt == 'exit':
        assert len(rows) == 1 and result['status'] == 'stopped'
    elif interrupt == 'breakpoint':
        assert result['status'] == 'stopped' and result['stop']['kind'] == 'breakpoint'
        assert rows[1]['linear_ip_probe']['hex'] == '58' and not result['errors']
    else:
        assert result['status'] == ('deadline' if interrupt == 'deadline' else 'error')
        assert result['errors'][0]['phase'] == 'linear_ip_probe' and result['errors'][0]['probe'] == 1
        assert 'hex' not in rows[1]['linear_ip_probe']
    assert owner.probe._request_deadline is None


def test_busy_sampler_never_opens_a_memory_read(tmp_path):
    owner = paused_session(tmp_path)
    owner._keyboard_leases = {'a': 1}
    result = sample_contexts(owner, linear_bytes=1)
    assert result['status'] == 'stopped' and result['errors']
    assert not owner.probe.reads


@pytest.mark.parametrize('field', ['instance', 'program'])
def test_changed_guest_at_terminal_stop_is_never_read(monkeypatch, field):
    from contextlib import contextmanager
    from test_z_rust_dos_contexts import Session

    session = Session()
    after = session.queue('breakpoint', 'breakpoint')
    after['status'][field] = 'fedcba9876543210' if field == 'instance' else 'OTHER.COM'

    @contextmanager
    def only_entry(owner, *, expected):
        if expected['stop']['reason'] != 'program_start':
            pytest.fail('Opened the RAM reader on a different guest')
        yield lambda addr, size: b'X' * size

    monkeypatch.setattr('fdisbull.rust_dos_ram.paused_linear_reader', only_entry)
    result = sample_contexts(session, probes=2, linear_bytes=1)
    assert result['status'] == 'stopped' and result['stop']['kind'] == 'breakpoint'
    assert result['errors'] and len(session.advances) == len(result['observations']) == 1


def test_register_only_protected_pause_is_an_unqualified_candidate(tmp_path):
    session = paused_session(tmp_path)
    result = sample_contexts(session)
    assert result['status'] == 'stopped' and not result['errors']
    candidate, = result['selector_candidates']
    assert candidate['qualified'] is False and candidate['selector'] == '0x8'
    assert candidate['observed_ips'] == [hex(BASE)]
    assert not session.probe.reads


def test_protected_virtual_flag_never_becomes_a_selector_hypothesis(tmp_path):
    session = paused_session(tmp_path)
    session.probe.current['stop']['registers']['eflags'] = '00020202'
    result = sample_contexts(session)
    assert result['status'] == 'stopped' and not result['selector_candidates']
