"""Stopped hook failures must preserve exactly the actions already completed."""
import pytest

from test_qemu_hooks import Harness, _stop


@pytest.mark.parametrize('once', [True, False], ids=['once', 'repeat'])
@pytest.mark.parametrize('stop_on_hook', [True, False], ids=['stop', 'continue'])
def test_guard_after_layer_action_retains_prefix_and_closes(once, stop_on_hook):
    session = Harness()
    edit = {'eax': {'expected': 1, 'value': 2}}
    hook = session.hook(0x1000, once=once, max_hits=3, actions=[
        {'op': 'layers', 'layers': ['first']},
        {'op': 'registers', 'registers': edit},
        {'op': 'layers', 'layers': ['unreachable']},
    ])
    stop = _stop('breakpoint', hook['breakpoint_id'])
    next_stop = _stop('guest_exit')
    session.queue = [stop, next_stop]

    def reject(registers):
        session.calls.append(('refused', registers))
        raise ValueError('guard differs')

    session.write_registers = reject
    with pytest.raises(ValueError, match='guard differs') as failure:
        session._run_with_hooks(timeout_ms=1000, stop_on_hook=stop_on_hook)

    assert session.closed and failure.value.result is stop
    assert session.calls == [('execute', 'c'), ('layers', ['first']), ('refused', edit)]
    assert session.queue == [next_stop]
    assert all(name != 'hook-hit' for name, _ in session.events)
    failed, = [row for name, row in session.events if name == 'hook-failed']
    assert failed['hook'] == hook['hook'] and failed['breakpoint_id'] == hook['breakpoint_id']
    assert failed['stop'] == stop and failed['stop'] is not stop
    assert failed['error'] == 'guard differs' and failed['hit'] == 1
    assert failed['actions'] == [{'op': 'layers', 'result': {'active': ['first']}}]
    assert failed['extra_guest_bytes'] == 0


def test_foreign_and_deleted_ids_cannot_remove_replacement_at_same_address():
    left, right = Harness(), Harness()
    actions = [{'op': 'layers', 'layers': []}]
    old = left.hook(0x1000, actions=actions)
    other = right.hook(0x1000, actions=actions)
    assert left.delete_hook(old['hook'])['deleted']
    current = left.hook(0x1000, actions=actions)
    assert len({item['hook'] for item in (old, current, other)}) == 3
    for stale in (other, old):
        with pytest.raises(ValueError, match='Unknown live hook'):
            left.delete_hook(stale['hook'])
        assert left.hooks()['hooks'] == [current]
        assert left.points == {current['breakpoint_id']: 0x1000}
        assert right.hooks()['hooks'] == [other]
    assert left.delete_hook(current['hook'])['deleted'] and not left.points
    assert right.delete_hook(other['hook'])['deleted'] and not right.points
