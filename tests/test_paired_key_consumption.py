"""Host checks for the paired guest's bounded keyboard observations."""
import pytest

from test_paired_key_consumption_native import _check_guest


@pytest.mark.parametrize('phase, packet, edges, count, active', [
    ('ready',     '0000000000 0000000000000000 ffffffff', 0, 0, 0),
    ('first',     '0200010004 011e000000000000 04ffffff', 2, 1, 4),
    ('only_ctrl', '0300010004 011e000000000000 04ffffff', 3, 1, 4),
    ('released',  '0400010000 011e000000000000 04ffffff', 4, 1, 0),
    ('done',      '0c00040000 011e611e611e411e 04000002', 12, 4, 0),
])
def test_paired_keyboard_checks_every_guest_field(phase, packet, edges, count, active):
    expected = dict(edges=edges, count=count, active=active)
    raw = bytes.fromhex(packet)
    _check_guest(raw, {}, phase, **expected)
    for index in range(len(raw)):
        wrong = bytearray(raw)
        wrong[index] ^= 1
        with pytest.raises(AssertionError):
            _check_guest(wrong, {}, phase, **expected)


def test_unexpected_edge_and_word_ordinals_survive_failed_comparison():
    # The four expected words alone could conceal an extra press.
    row = {}
    extra = bytes.fromhex('0c0d040500 011e611e611e411e 04000002')
    with pytest.raises(AssertionError):
        _check_guest(extra, row, 'done', edges=12, count=4, active=0)
    assert row['done']['first_bad_edge'] == 13
    assert row['done']['first_bad_word'] == 5
