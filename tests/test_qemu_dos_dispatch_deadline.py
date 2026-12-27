"""A pre-dispatch deadline is a stopped timeout with no breakpoint hits."""
from copy import deepcopy
import json

import pytest

from fdisbull.qemu_machine import _TrackingDeadline
from test_qemu_dos_async_resume import owned


@pytest.mark.parametrize(('action', 'command'), [('step', 's'), ('run', 'c')])
def test_dos_pre_dispatch_deadline_keeps_private_callback_and_empty_hits(owned, monkeypatch, action, command):
    session, peer = owned.session, owned.peer
    original = deepcopy(session.breakpoints)
    assert session._return_breakpoint in original
    seen = []

    def expire(remote, request, deadline):
        assert remote is peer
        seen.append(request)
        raise _TrackingDeadline('No execution budget remains')

    monkeypatch.setattr(session, '_native_execute', expire)
    result = getattr(session, action)(timeout_ms=1000)
    assert seen == [command]
    assert result['outcome'] == 'timeout' and result['timed_out']
    reason = result['session']['stop_reason']
    assert reason['kind'] == 'timeout' and reason['origin'] == 'deadline-before-dispatch'
    assert result['session']['state'] == 'stopped' and reason['breakpoint_ids'] == result['breakpoints'] == []
    assert session._process['state'] == 'active' and session._process['termination'] is None
    assert session.breakpoints == original and not owned.closed
    assert not peer.requests and not any(c in ('cont', 'stop') for c, _, _ in peer.commands)
    assert session._deadline is None and session.vm.operation_deadline is None
    raw, = session.project.db.execute(
        'SELECT evidence FROM debug_events WHERE run=? AND operation=? ORDER BY sequence DESC LIMIT 1',
        (session.run_id, 'machine-' + action)).fetchone()
    assert json.loads(raw)['session']['stop_reason'] == reason
