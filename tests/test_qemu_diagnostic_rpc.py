"""Ordered diagnostics on the stopped DOS process peer."""
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_diagnostic_rpc import COMMAND, READ, CAPACITY
from test_qemu_dos_async_resume import owned


def test_cpu_uses_one_stopped_reply_and_retains_only_diagnostic_text(owned):
    s = owned.session
    empty = s.call(READ, dict(limit=1))
    assert empty['output'] == [] and empty['next_cursor'] is None
    response = s.call(COMMAND, dict(command='CPU'))
    assert 'EIP=00000100' in response['raw_output']
    assert 'GDT base=00000000 limit=00000000' in response['raw_output']
    assert response['unparsed_output'] == response['raw_output']
    assert response['accepted'] and response['parse_status'] == 'failed'
    assert [args for method, args, _ in owned.peer.commands if method == 'human-monitor-command'] == [
        {'command-line': 'info registers'}]
    assert not owned.peer.requests and not owned.peer.reads
    page = s.call(READ, dict(cursor='out-0000', limit=10))
    assert page['output'][0]['message'] == response['raw_output']
    assert page['state_revision'] == empty['state_revision'] == response['state_revision']
    page['output'][0]['message'] = 'client mutation'
    assert s.call(READ, dict(limit=1))['output'][0]['message'] == response['raw_output']


def test_retention_has_one_inclusive_boundary_no_repeated_rows(owned):
    s = owned.session
    for _ in range(CAPACITY + 3):
        s.call(COMMAND, dict(command='HELP'))
    assert len(s.vm._dos_diagnostic_records) == 1024
    assert not any(k == 'human-monitor-command' for k, _, _ in owned.peer.commands)
    for cursor in ('out-0', 'out-2', 'out-1028', 'out-18446744073709551615'):
        with pytest.raises(DebuggerError, match='CURSOR_EXPIRED'):
            s.call(READ, dict(cursor=cursor, limit=2))
    cursor = 'out-3'
    seen = []
    while cursor:
        result = s.call(READ, dict(cursor=cursor, limit=73))
        seen.extend(row['sequence'] for row in result['output'])
        cursor = result['next_cursor']
        if cursor:
            assert cursor == f'out-{seen[-1]}'
        assert len(seen) <= CAPACITY
    assert seen == list(range(4, 1028))
    assert not s.call(READ, dict(cursor='out-1027', limit=1))['output']
    assert s.call(READ, dict(limit=2**32 - 1))['next_cursor'] is None


@pytest.mark.parametrize('params', [
    {}, dict(limit=0), dict(limit=-1), dict(limit=True), dict(limit=1.0), dict(limit=2**32),
    dict(limit=1, offset=0), dict(limit=1, identity='other'),
    *[dict(cursor=k, limit=2) for k in ('out-', 'out-18446744073709551616', 0, True, 'out--1', 'out-１',
                                        'OUT-1', 'trace-2', 'out-1\n', 'out-1.2')],
])
def test_bad_cursor_or_limit_never_queries_native_owner(owned, params):
    with pytest.raises(ValueError):
        owned.session.call(READ, params)
    assert not owned.peer.commands


@pytest.mark.parametrize('params', [
    {}, dict(command='help'), dict(command=None), dict(command=['CPU']), dict(command=''),
    dict(command='PIC '), dict(command='CPU\nPIC'), dict(command='HELP', detail=True),
    dict(command='info registers'), dict(command='CPU', session_id='other'),
])
def test_diagnostics_accept_only_three_exact_requests(owned, params):
    with pytest.raises(ValueError):
        owned.session.call(COMMAND, params)
    assert not owned.peer.commands and not hasattr(owned.vm, '_dos_diagnostic_records')


@pytest.mark.parametrize('fault', [
    'unsupported', 'incomplete', 'oversized', 'empty', 'revision', 'channel', 'deadline',
    'running', 'multiple-cpus', 'closed', 'single-pic', 'partial-irr', 'repeated-pic',
])
def test_failed_observation_neither_appends_nor_retries(owned, monkeypatch, fault):
    s, peer = owned.session, owned.peer
    s.call(COMMAND, dict(command='HELP'))
    calls = []
    original = peer.call
    def query(command, arguments=None, **kwargs):
        if command != 'human-monitor-command':
            return original(command, arguments, **kwargs)
        calls.append(arguments)
        assert arguments == {'command-line': 'info pic'}
        if fault == 'unsupported':
            return 'Unknown command'
        if fault == 'incomplete':
            return {}
        if fault == 'single-pic':
            return 'pic1: irr=00'
        if fault == 'partial-irr':
            return 'pic0: irr=00\npic1: irr=0'
        if fault == 'repeated-pic':
            return 'pic0: irr=00\npic1: irr=00\npic0: irr=88'
        if fault == 'oversized':
            return 'pic0: irr=' + '0' * 16384
        if fault == 'empty':
            return '  '
        if fault == 'channel':
            peer.socket = None
        if fault == 'revision':
            s.vm.session_revision.effect()
        if fault == 'deadline':
            s._rpc_deadline = time.monotonic() - 1
        return 'pic0: irr=00 imr=00 isr=00\npic1: irr=00 imr=00 isr=00'
    monkeypatch.setattr(peer, 'call', query)
    if fault == 'running':
        peer.running = True
    elif fault == 'multiple-cpus':
        s.vm.machine_configuration['cpus'] = 2
    elif fault == 'closed':
        s.closed = True
    with pytest.raises((ValueError, TimeoutError)):
        s.call(COMMAND, dict(command='PIC'))
    assert len(s.vm._dos_diagnostic_records) == 1
    assert len(calls) == int(fault not in ('running', 'multiple-cpus', 'closed'))


@pytest.mark.parametrize('cpu', [
    'EIP=00000100', 'GDT= 00000000 0000ffff', 'EIP=00000100\nGDT= 12345678 00010000',
    'EIP=00000100\nGDT= 00000000 0000ffff\nGDT= 12345678 0000ffff',
])
def test_cpu_rejects_incomplete_or_ambiguous_responses(owned, monkeypatch, cpu):
    original = owned.peer.call

    def query(method, arguments=None, **kwargs):
        if method == 'human-monitor-command':
            assert arguments == {'command-line': 'info registers'}
            return cpu
        return original(method, arguments, **kwargs)

    monkeypatch.setattr(owned.peer, 'call', query)
    with pytest.raises(DebuggerError):
        owned.session.call(COMMAND, dict(command='CPU'))
    assert owned.session.call(READ, dict(limit=1))['output'] == []


def test_raw_process_log_and_diagnostic_cursor_never_alias(owned):
    s = owned.session
    assert s.call(READ, dict(cursor='out-0', limit=1))['output'] == []
    with pytest.raises(DebuggerError, match='CURSOR_EXPIRED'):
        s.call(READ, dict(cursor='out-1', limit=1))
    with pytest.raises(ValueError):
        s.call(READ, dict(cursor=0, limit=1, identity='process-log'))
