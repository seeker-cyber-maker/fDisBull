"""A stopped embedded-LE match cannot reauthorize original DOS controls."""
from copy import deepcopy
from functools import partial

import pytest

from fdisbull import qemu_dos_checkpoint
from fdisbull.qemu_layers import LAYER_COMMANDS
from test_qemu_dos_le_trace import active_le, retire_mz_and_rebind
from test_qemu_dos_source_admission import owned


def test_retired_mz_controls_stay_refused_with_fresh_le_binding(active_le, monkeypatch):
    o = active_le
    s, peer = o.session, o.peer
    s.capabilities = dict(code_layers=True)
    s.vm.qmp_commands = LAYER_COMMANDS
    s._reset_native_layers()
    s._qemu_hooks = {}
    fresh = retire_mz_and_rebind(o)
    mapping = s._process['source_mapping']
    assert mapping['live'] is False and mapping['live_ranges'] == []
    address = hex(o.project.regions(1)[0].start)

    # Give the protected-mode loader check its strongest possible result.
    # The authored peer has no DOS helper. Keep the independent source epoch
    # check and every public operation's address resolution intact.
    monkeypatch.setattr(qemu_dos_checkpoint, '_origin', lambda session: {})
    monkeypatch.setattr(qemu_dos_checkpoint, '_verify_process',
                        lambda session, process, origin: None)

    def observe(command, arguments=None, **kwargs):
        if command == 'x-fdisbull-layer-observe':
            assert arguments is None
            return {'generation': 0, 'execution-bytes': 0}
        return peer.call(command, arguments, **kwargs)

    s.vm.qmp.call = observe
    peer.memory = partial(peer.memory, timeout_ms=10000)

    def controls():
        return deepcopy((s._process, s._runtime_epoch, peer.cpu, peer.memory_regions,
                         s.breakpoints, s.next_bp, s._qemu_hooks, s._layer_generation,
                         s._layer_active, s._layer_ram_base, s._layer_ram_applied,
                         s._layer_exec_base, s._layer_exec, o.project.db.total_changes))

    before = controls()
    for operation in (
        partial(s.code, address, space='source'),
        partial(s.capture_code, address, space='source'),
        partial(s.layer_patch, 'refused', address, space='source', kind='execute',
                expected_hex='90', data_hex='91', activate=False),
        partial(s.branch, 'refused', address),
        partial(s.cave, 'refused', address=address, return_to=address, code_hex='90'),
        partial(s.hook, address, space='source', actions=[dict(op='layers', layers=[])]),
    ):
        with pytest.raises(ValueError, match='active initial DOS process epoch'):
            operation()
        assert controls() == before

    # The authored LE entry still decodes on its explicit linear RAM view.
    view = s.code(0x50040, length=4, space='linear', view='ram')
    assert view['hex'] == '6a006a01' and view['project_address'] is None
    assert [item['bytes'] for item in view['instructions']] == ['6a00', '6a01']
    current = s.dos_source_binding(refresh=True)
    assert current['live'] and current['binding_id'] == fresh['binding_id']
    assert controls() == before
    assert not (o.intervals or o.requests or o.closed or s.closed or peer.running)
