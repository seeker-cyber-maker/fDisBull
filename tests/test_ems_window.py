"""Boundary checks for the authored EMS process witness. These do not boot a manager."""
from copy import deepcopy
import struct
from types import SimpleNamespace

import pytest

from support import ems_window as ems


def test_restore_reads_the_stopped_page_before_resuming(monkeypatch):
    actions = []
    monkeypatch.setattr(ems, 'observe', lambda debug, stage: actions.append(('read', stage)))
    ems.sequence(None, lambda debug, pc: actions.append(('run', pc)), 2, 4, resume=True)
    assert actions == [('read', 2), ('run', 0x71234), ('read', 3), ('run', 0x71254), ('read', 4)]


def test_release_never_reads_the_previous_window():
    def read(address, *, length, space):
        assert (address, length, space) == (0x71200, 12, 'virtual')
        return dict(hex=struct.pack('<4sBBHHH', b'EMS1', 4, 0, 0x3000, 1, 0xe000).hex())
    debug = SimpleNamespace(memory=read,
                            registers=lambda: dict(cpu_mode='v86', linear_pc='0x71254', address_state=dict(paging=True)),
                            dos_process_info=lambda: dict(psp_segment=0x3000, source_mapping=dict(live=False)))
    assert ems.observe(debug, 4)['pages'] == []


def _rows(owner):
    for stage in range(1, 5):
        pages = [] if stage == 4 else list(range(stage % 2 * 4, stage % 2 * 4 + 4))
        yield dict(stage=stage, psp=0x3000, handle=1, frame=0xe0000, pages=pages,
                   layers=[f'{owner}-{i}' for i in pages], sha256=str(stage % 2))


@pytest.mark.parametrize('checkpoint', [1, 2])
def test_continuation_requires_the_same_backing_and_fresh_layers(checkpoint):
    original = list(_rows('producer'))
    restored = list(_rows('receiver'))[checkpoint - 1:]
    ems.verify_continuation(original, restored, checkpoint)
    for key in ('psp', 'handle', 'frame', 'sha256', 'pages', 'stage'):
        changed = deepcopy(restored)
        changed[0][key] = None
        with pytest.raises(AssertionError):
            ems.verify_continuation(original, changed, checkpoint)
    with pytest.raises(AssertionError):
        ems.verify_continuation(original, original[checkpoint - 1:], checkpoint)
    with pytest.raises(AssertionError):
        ems.verify_continuation(original, restored[1:], checkpoint)


def test_reuse_of_a_single_physical_page_fails_even_if_both_runs_agree():
    original, restored = list(_rows('producer')), list(_rows('receiver'))
    for rows in (original, restored):
        rows[1]['pages'][-1] = rows[0]['pages'][0]
    with pytest.raises(AssertionError):
        ems.verify_continuation(original, restored, 1)
